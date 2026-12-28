"""RAG 云端召回（7.4、18.6 R17、18.7）：实体全文 top-k + 语义 top-k，RRF 融合，再取命中实体的一跳邻居（按时间切片）。

防剧透：给了 book_id 和 max_chapter 时，只用在该书 max_chapter 之前（含）已有出场登记（appearance）的实体与关系。
shortcut: 分析同事若在 routers/search.py 提供同样的召回，可改为复用；这里自带一份，避免互相等待。
"""
from __future__ import annotations

import re
import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncConnection

from .. import crud, db
from ..errors import bad_request

DIM = 1024
RRF_K = 60
_VISIBLE = """(CAST(:book AS uuid) IS NULL OR CAST(:mc AS int) IS NULL OR EXISTS (
                 SELECT 1 FROM appearance a WHERE a.entity_id = {e}.id AND a.deleted_at IS NULL AND a.book_id = :book
                    AND (lower_inf(a.chapters) OR lower(a.chapters) <= :mc)))"""
_COLS = "e.id, e.type, e.name, e.aliases, e.summary, e.attrs, e.tags"


def _clean_terms(terms: list[str]) -> list[str]:
    out = []
    for t in terms[:50]:
        t = re.sub(r"[^\w]", "", str(t), flags=re.UNICODE)
        if t and t not in out:
            out.append(t)
    return out


async def _try_set(c: AsyncConnection, name: str, value: str) -> None:
    sp = await c.begin_nested()
    try:
        await db.execute(c, "SELECT set_config(:n, :v, true)", n=name, v=value)
        await sp.commit()
    except Exception:  # noqa: BLE001  旧版 pgvector 没有这个参数
        await sp.rollback()


async def fts(c: AsyncConnection, w: uuid.UUID, terms: list[str], book: uuid.UUID | None, mc: int | None, k: int) -> list[dict]:
    terms = _clean_terms(terms)
    if not terms:
        return []
    q = " | ".join(f"'{t}'" for t in terms)
    return await db.rows(c, f"""
        WITH t AS (SELECT ARRAY(SELECT jsonb_array_elements_text(CAST(:terms AS jsonb))) AS a, to_tsquery('simple', :q) AS q)
        SELECT {_COLS},
               (CASE WHEN e.search_tsv IS NOT NULL THEN ts_rank_cd(e.search_tsv, t.q) ELSE 0 END)
               + (CASE WHEN e.name = ANY(t.a) OR e.aliases && t.a THEN 1 ELSE 0 END) AS score
          FROM entity e, t
         WHERE e.world_id = :w AND e.deleted_at IS NULL AND {_VISIBLE.format(e='e')}
               AND (e.search_tsv @@ t.q OR e.name = ANY(t.a) OR e.aliases && t.a)
         ORDER BY score DESC, e.name LIMIT :k""", terms=terms, q=q, w=w, book=book, mc=mc, k=k)


async def semantic(c: AsyncConnection, w: uuid.UUID, vec: list[float], book: uuid.UUID | None, mc: int | None, k: int) -> list[dict]:
    n = await db.scalar(c, "SELECT count(*) FROM entity_embedding WHERE world_id = :w", w=w)
    if not n:
        return []
    await _try_set(c, "hnsw.iterative_scan", "relaxed_order")
    await _try_set(c, "hnsw.ef_search", "100")
    exact = n < 20000     # R17：向量少于 2 万条时不走 HNSW，精确扫描；SET LOCAL 只对这条查询生效，查完恢复
    if exact:
        await db.execute(c, "SELECT set_config('enable_indexscan', 'off', true)")
    try:
        return await db.rows(c, f"""
            SELECT {_COLS}, em.embedding <=> CAST(:v AS vector) AS dist
              FROM entity_embedding em JOIN entity e ON e.id = em.entity_id AND e.world_id = em.world_id
             WHERE em.world_id = :w AND em.model = 'bge-m3' AND e.deleted_at IS NULL AND {_VISIBLE.format(e='e')}
             ORDER BY em.embedding <=> CAST(:v AS vector) LIMIT :k""", v=vec, w=w, book=book, mc=mc, k=k)
    finally:
        if exact:
            await db.execute(c, "SELECT set_config('enable_indexscan', 'on', true)")


async def neighbors(c: AsyncConnection, w: uuid.UUID, ids: list[str], book: uuid.UUID | None, mc: int | None) -> list[dict]:
    if not ids:
        return []
    rs = await db.rows(c, f"""
        WITH h AS (SELECT ARRAY(SELECT CAST(jsonb_array_elements_text(CAST(:ids AS jsonb)) AS uuid)) AS a)
        SELECT r.id, r.src, r.dst, r.type, r.attrs, r.book_id, r.chapters, r.years,
               o.id AS other_id, o.name AS other_name, o.type AS other_type
          FROM relation r, h JOIN entity o ON o.world_id = :w
         WHERE r.world_id = :w AND r.deleted_at IS NULL AND o.deleted_at IS NULL
               AND o.id = CASE WHEN r.src = ANY(h.a) THEN r.dst ELSE r.src END AND (r.src = ANY(h.a) OR r.dst = ANY(h.a))
               AND (CAST(:book AS uuid) IS NULL OR r.book_id IS NULL
                    OR (r.book_id = :book AND (CAST(:mc AS int) IS NULL OR r.chapters IS NULL OR r.chapters @> CAST(:mc AS int))))
               AND {_VISIBLE.format(e='o')}
         LIMIT 200""", ids=ids, w=w, book=book, mc=mc)
    return [crud.norm(r) for r in rs]


async def retrieve(c: AsyncConnection, w: uuid.UUID, *, terms: list[str], embedding: list[float] | None, book_id: uuid.UUID | None,
                   max_chapter: int | None, k: int = 20) -> dict[str, Any]:
    k = max(1, min(k, 50))
    if embedding is not None and (len(embedding) != DIM or not all(isinstance(x, (int, float)) for x in embedding)):
        raise bad_request(f"embedding 必须是 {DIM} 维数字数组")
    a = await fts(c, w, terms, book_id, max_chapter, k)
    b = await semantic(c, w, embedding, book_id, max_chapter, k) if embedding else []
    merged: dict[str, dict] = {}
    for src, lst in (("fts", a), ("sem", b)):
        for rank, e in enumerate(lst, 1):
            m = merged.setdefault(str(e["id"]), {k_: v for k_, v in e.items() if k_ not in ("score", "dist")} | {"rrf": 0.0, "sources": []})
            m["rrf"] += 1.0 / (RRF_K + rank)
            m["sources"].append(src)
    ents = sorted(merged.values(), key=lambda x: -x["rrf"])[:k]
    return {"entities": ents, "neighbors": await neighbors(c, w, [str(e["id"]) for e in ents], book_id, max_chapter)}
