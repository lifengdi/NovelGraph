"""检索（5.5、R17）：关键字（jieba + simple tsquery）、名字前缀、条件筛选、向量，结果 RRF 合并；疑似重复。"""
from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from .. import db
from ..deps import conn, require_role
from ..errors import bad_request
from ..services import rules_engine
from ..services.textindex import tokenize

router = APIRouter(tags=["search"])

RRF_K = 60
EXACT_SCAN_BELOW = 20000   # R17：世界内向量少于这个数时精确扫描


class SearchIn(BaseModel):
    q: str = ""
    types: list[str] | None = None
    tags: list[str] | None = None
    attrs: dict[str, Any] | None = None
    embedding: list[float] | None = None
    book: uuid.UUID | None = None            # 章节检索的范围
    limit: int = Field(20, ge=1, le=100)


def _like(s: str) -> str:
    return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _rrf(lanes: dict[str, list[Any]]) -> dict[Any, tuple[float, list[str]]]:
    out: dict[Any, tuple[float, list[str]]] = {}
    for name, ids in lanes.items():
        for rank, i in enumerate(ids, 1):
            s, src = out.get(i, (0.0, []))
            out[i] = (s + 1.0 / (RRF_K + rank), src + [name])
    return out


@router.post("/worlds/{w}/search")
async def search(w: uuid.UUID, body: SearchIn, c: AsyncConnection = Depends(conn)):
    await require_role(c, w, "viewer")
    q = body.q.strip()
    if body.embedding is not None and len(body.embedding) != 1024:
        raise bad_request("embedding 必须是 1024 维（bge-m3）", got=len(body.embedding))
    flt = """e.world_id = :w AND e.deleted_at IS NULL
             AND (CAST(:types AS jsonb) IS NULL OR e.type IN (SELECT jsonb_array_elements_text(CAST(:types AS jsonb))))
             AND (CAST(:tags AS jsonb) IS NULL OR e.tags @> ARRAY(SELECT jsonb_array_elements_text(CAST(:tags AS jsonb))))
             AND (CAST(:attrs AS jsonb) IS NULL OR e.attrs @> CAST(:attrs AS jsonb))"""
    fp = dict(w=w, types=body.types, tags=body.tags, attrs=body.attrs)
    lim = body.limit * 3
    lanes: dict[str, list[uuid.UUID]] = {}
    info: dict[uuid.UUID, dict] = {}

    def keep(rows: list[dict]) -> list[uuid.UUID]:
        for r in rows:
            info.setdefault(r["id"], {"id": r["id"], "type": r["type"], "name": r["name"], "summary": r.get("summary"), "tags": r.get("tags")})
        return [r["id"] for r in rows]

    tokens = await tokenize(c, w, q) if q else []
    if tokens:
        tq = " ".join(dict.fromkeys(tokens))
        lanes["keyword"] = keep(await db.rows(c, f"""
            SELECT e.id, e.type, e.name, e.summary, e.tags FROM entity e
             WHERE {flt} AND e.search_tsv @@ websearch_to_tsquery('simple', :tq)
             ORDER BY ts_rank_cd(e.search_tsv, websearch_to_tsquery('simple', :tq)) DESC, e.id LIMIT :lim""", tq=tq, lim=lim, **fp))
        lanes["prefix"] = keep(await db.rows(c, f"""
            SELECT e.id, e.type, e.name, e.summary, e.tags FROM entity e
             WHERE {flt} AND e.name LIKE :p ESCAPE '\\' ORDER BY length(e.name), e.name, e.id LIMIT :lim""", p=_like(q) + "%", lim=lim, **fp))
    elif not q and body.embedding is None:
        # 只有筛选条件：按名字列出
        lanes["filter"] = keep(await db.rows(c, f"""SELECT e.id, e.type, e.name, e.summary, e.tags FROM entity e
                                                     WHERE {flt} ORDER BY e.type, e.name, e.id LIMIT :lim""", lim=body.limit, **fp))

    chapters: list[dict] = []
    if tokens:
        encrypted = await db.scalar(c, "SELECT encrypt_body FROM world WHERE id = :w", w=w)
        if not encrypted:        # 只有明文世界才有 chapter.search_tsv
            chapters = await db.rows(c, """
                SELECT ch.id, ch.book_id, ch.no, ch.title, left(coalesce(ch.outline, ''), 120) AS outline,
                       ts_rank_cd(ch.search_tsv, websearch_to_tsquery('simple', :tq)) AS rank
                  FROM chapter ch
                 WHERE ch.world_id = :w AND ch.deleted_at IS NULL AND (CAST(:book AS uuid) IS NULL OR ch.book_id = :book)
                   AND ch.search_tsv @@ websearch_to_tsquery('simple', :tq)
                 ORDER BY rank DESC, ch.book_id, ch.no LIMIT :lim""", w=w, tq=" ".join(dict.fromkeys(tokens)), book=body.book, lim=body.limit)

    sem_only: list[uuid.UUID] = []
    if body.embedding is not None:
        n = await db.scalar(c, "SELECT count(*) FROM entity_embedding WHERE world_id = :w AND model = 'bge-m3'", w=w)
        await c.execute(text("SET LOCAL hnsw.iterative_scan = relaxed_order"))
        await c.execute(text("SET LOCAL hnsw.ef_search = 100"))
        if n < EXACT_SCAN_BELOW:
            await c.execute(text("SET LOCAL enable_indexscan = off"))     # 只作用于下面这条查询，用完恢复
        try:
            lanes["semantic"] = keep(await db.rows(c, f"""
                SELECT e.id, e.type, e.name, e.summary, e.tags FROM entity_embedding ee JOIN entity e ON e.id = ee.entity_id
                 WHERE ee.world_id = :w AND ee.model = 'bge-m3' AND {flt}
                 ORDER BY ee.embedding <=> CAST(:v AS vector), e.id LIMIT :lim""",
                v="[" + ",".join(repr(float(x)) for x in body.embedding) + "]", lim=lim, **fp))
        finally:
            await c.execute(text("SET LOCAL enable_indexscan = on"))
        sem_only = [i for i in lanes["semantic"] if not any(i in v for k, v in lanes.items() if k != "semantic")]

    merged = _rrf({k: v for k, v in lanes.items()})
    ranked = sorted(merged.items(), key=lambda kv: (-kv[1][0], str(kv[0])))
    settings = [{**info[i], "score": round(s, 5), "sources": src} for i, (s, src) in ranked if i not in sem_only][:body.limit]
    semantic = [{**info[i], "score": round(merged[i][0], 5), "sources": merged[i][1]} for i in sem_only][:body.limit]
    return {"query": q, "tokens": tokens, "settings": settings, "chapters": chapters, "semantic": semantic}


@router.get("/worlds/{w}/duplicates")
async def duplicates(w: uuid.UUID, threshold: float = Query(88, ge=50, le=100), type: str | None = None,
                     c: AsyncConnection = Depends(conn)):
    await require_role(c, w, "viewer")
    ents = await db.rows(c, """SELECT id, type, name, aliases FROM entity WHERE world_id = :w AND deleted_at IS NULL
                                AND (CAST(:t AS text) IS NULL OR type = :t)""", w=w, t=type)
    pairs = rules_engine.similar_pairs(ents, threshold)
    return {"threshold": threshold, "pairs": pairs}
