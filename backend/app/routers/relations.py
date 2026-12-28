"""关系 CRUD，校验关系类型元数据（双向、必须带区间、互斥、起点终点类型）。区间用 [from, to)。"""
from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, Header, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncConnection

from .. import crud, db
from ..deps import conn, require_role, version_header, world_role
from ..errors import ApiError, bad_request, conflict, not_found
from . import schemas as sch

router = APIRouter(tags=["relations"])

COLS = ["id", "world_id", "book_id", "src", "dst", "type", "chapters", "years", "attrs", "version", "created_at", "updated_at", "deleted_at"]
RELATION = crud.Resource("relation", ["src", "dst", "type", "book_id", "chapters", "years", "attrs"], read_cols=COLS, label="关系")


class RelationIn(BaseModel):
    src: uuid.UUID
    dst: uuid.UUID
    type: str = Field(min_length=1, max_length=30)
    book_id: uuid.UUID | None = None
    chapters: list[int | None] | None = None
    years: list[int | None] | None = None
    attrs: dict[str, Any] = {}


class RelationPatch(BaseModel):
    src: uuid.UUID | None = None
    dst: uuid.UUID | None = None
    type: str | None = None
    book_id: uuid.UUID | None = None
    chapters: list[int | None] | None = None
    years: list[int | None] | None = None
    attrs: dict[str, Any] | None = None


def _rng(v: list | None) -> tuple[int | None, int | None] | None:
    if v is None:
        return None
    a, b = (list(v) + [None, None])[:2]
    if a is not None and b is not None and a >= b:
        raise bad_request("区间 [from, to) 要求 from < to")
    return a, b


def _overlap(x: tuple | None, y: tuple | None) -> bool:
    """None 表示不限（全部时间）。"""
    if x is None or y is None:
        return True
    lo = max(v for v in (x[0], y[0]) if v is not None) if any(v is not None for v in (x[0], y[0])) else None
    hi = min(v for v in (x[1], y[1]) if v is not None) if any(v is not None for v in (x[1], y[1])) else None
    return lo is None or hi is None or lo < hi


async def validate(c: AsyncConnection, w: uuid.UUID, r: dict, self_id: uuid.UUID | None = None) -> None:
    if r["src"] == r["dst"]:
        raise bad_request("关系的两端不能是同一个设定")
    ends = await db.rows(c, "SELECT id, type FROM entity WHERE world_id = :w AND deleted_at IS NULL AND id = ANY(CAST(:ids AS uuid[]))",
                         w=w, ids=crud.pg_array([r["src"], r["dst"]]))
    types = {e["id"]: e["type"] for e in ends}
    if r["src"] not in types or r["dst"] not in types:
        raise bad_request("起点或终点设定不存在")
    if r.get("chapters") is not None and not r.get("book_id"):
        raise bad_request("章节区间需要同时指定 book_id")
    if r.get("chapters") is not None and r.get("years") is not None:
        raise bad_request("章节区间和世界历区间不能同时填")
    if r.get("book_id") and r.get("years") is not None:
        raise bad_request("书内关系只用章节区间")
    if r.get("book_id") and not await db.scalar(c, "SELECT 1 FROM book WHERE id = :b AND world_id = :w AND deleted_at IS NULL", b=r["book_id"], w=w):
        raise bad_request("书不存在")
    rc, ry = _rng(r.get("chapters")), _rng(r.get("years"))
    meta = (await sch.relation_type_meta(c, w))
    if not meta:
        return                                      # 空白预设：没有定义任何关系类型时不限制
    m = meta.get(r["type"])
    if not m:
        raise bad_request(f"未定义的关系类型：{r['type']}")
    st, dt = types[r["src"]], types[r["dst"]]
    fa, ta = m.get("src_types") or [], m.get("dst_types") or []

    def ok(a: str, b: str) -> bool:
        return (not fa or a in fa) and (not ta or b in ta)
    if not (ok(st, dt) or (m.get("symmetric") and ok(dt, st))):
        raise bad_request(f"关系「{r['type']}」不允许 {st} → {dt}", allowed_from=fa, allowed_to=ta)
    if m.get("temporal") and rc is None and ry is None:
        raise bad_request(f"关系「{r['type']}」必须带区间（chapters 或 years）")
    if m.get("exclusive"):
        # 互斥：同一类型、同一书（或同为全局）、时间重叠的关系只能有一个；双向类型两端各算一次
        ends_sql = "(x.src = :s OR x.dst = :s OR x.src = :d OR x.dst = :d)" if m.get("symmetric") else "x.src = :s"
        others = await db.rows(c, f"""SELECT x.id, x.chapters, x.years FROM relation x
                                       WHERE x.world_id = :w AND x.deleted_at IS NULL AND x.type = :t AND {ends_sql}
                                         AND x.book_id IS NOT DISTINCT FROM :b AND (CAST(:me AS uuid) IS NULL OR x.id <> :me)""",
                               w=w, t=r["type"], s=r["src"], d=r["dst"], b=r.get("book_id"), me=self_id)
        mine = rc if rc is not None else ry
        for o in others:
            rng = o["chapters"] if o["chapters"] is not None else o["years"]
            orng = None if rng is None or rng.isempty else (rng.lower, rng.upper)
            if _overlap(mine, orng):
                raise ApiError(409, "exclusive_conflict", f"关系「{r['type']}」是互斥的，同一时间只能有一个，与已有关系重叠",
                               {"relation_id": str(o["id"])})


@router.get("/worlds/{w}/relations")
async def list_relations(w: uuid.UUID, entity: uuid.UUID | None = None, type: str | None = None, book: uuid.UUID | None = None,
                         chapter: int | None = None, year: int | None = None, limit: int = Query(200, ge=1, le=500),
                         after: uuid.UUID | None = None, c: AsyncConnection = Depends(conn)):
    """chapter 与 book 同时给出时按 3.5 做时间切片：书内关系 + 全局关系（按 year 过滤）。"""
    await world_role(c, w)
    where, p = ["r.world_id = :w", "r.deleted_at IS NULL"], {"w": w, "lim": limit}
    if entity:
        where.append("(r.src = :e OR r.dst = :e)")
        p["e"] = entity
    if type:
        where.append("r.type = :t")
        p["t"] = type
    if book and chapter is not None:
        if year is None:
            year = await db.scalar(c, "SELECT world_year FROM chapter WHERE book_id = :b AND no = :n AND deleted_at IS NULL", b=book, n=chapter)
        where.append("""((r.book_id = :b AND (r.chapters IS NULL OR r.chapters @> CAST(:n AS int)))
                         OR (r.book_id IS NULL AND (r.years IS NULL OR CAST(:y AS int) IS NULL OR r.years @> CAST(:y AS int))))""")
        p.update(b=book, n=chapter, y=year)
    elif book:
        where.append("r.book_id = :b")
        p["b"] = book
    if after:
        where.append("(r.created_at, r.id) > (SELECT created_at, id FROM relation WHERE id = :after AND world_id = :w)")
        p["after"] = after
    rs = await db.rows(c, f"""SELECT {', '.join('r.' + x for x in COLS)}, s.name AS src_name, d.name AS dst_name
                               FROM relation r JOIN entity s ON s.id = r.src JOIN entity d ON d.id = r.dst
                              WHERE {' AND '.join(where)} ORDER BY r.created_at, r.id LIMIT :lim""", **p)
    return [crud.norm(r) for r in rs]


@router.post("/worlds/{w}/relations")
async def create_relation(w: uuid.UUID, body: RelationIn, c: AsyncConnection = Depends(conn)):
    await require_role(c, w, "editor")
    d = body.model_dump()
    await validate(c, w, d)
    return await crud.create(c, RELATION, w, d)


@router.get("/worlds/{w}/relations/{rid}")
async def get_relation(w: uuid.UUID, rid: uuid.UUID, c: AsyncConnection = Depends(conn)):
    await world_role(c, w)
    return await crud.get(c, RELATION, w, rid)


@router.put("/worlds/{w}/relations/{rid}")
async def update_relation(w: uuid.UUID, rid: uuid.UUID, body: RelationPatch, version: int = Depends(version_header),
                          c: AsyncConnection = Depends(conn)):
    await require_role(c, w, "editor")
    cur = await crud.get(c, RELATION, w, rid)
    if cur["version"] != version:
        raise conflict(cur)
    patch = body.model_dump(exclude_unset=True)
    merged = {**cur, **patch}
    await validate(c, w, merged, rid)
    return await crud.update(c, RELATION, w, rid, version, patch)


@router.delete("/worlds/{w}/relations/{rid}")
async def delete_relation(w: uuid.UUID, rid: uuid.UUID, if_match: str | None = Header(None), c: AsyncConnection = Depends(conn)):
    await require_role(c, w, "editor")
    await crud.soft_delete(c, RELATION, w, rid, crud.if_match(if_match))
    return {"ok": True}


@router.post("/worlds/{w}/relations/{rid}/restore")
async def restore_relation(w: uuid.UUID, rid: uuid.UUID, c: AsyncConnection = Depends(conn)):
    await require_role(c, w, "editor")
    cur = await crud.get(c, RELATION, w, rid, include_deleted=True)
    if not await db.scalar(c, "SELECT count(*) = 2 FROM entity WHERE id IN (:a, :b) AND deleted_at IS NULL", a=cur["src"], b=cur["dst"]):
        raise ApiError(409, "dependency_deleted", "关系两端的设定还在回收站里，先恢复它们")
    return await crud.restore(c, RELATION, w, rid)
