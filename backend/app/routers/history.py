"""历史（history 表）：查询、字段级对比、按字段回滚（走乐观锁）。密文字段在 history 里本来就不存（R25）。"""
from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncConnection

from .. import crud, db
from ..deps import conn, require_role, world_role
from ..errors import ApiError, bad_request, conflict, not_found
from . import chapters as ch_mod
from . import entities as ent_mod

router = APIRouter(tags=["history"])

# 可回滚的表 → 可回滚的列（不含 id、version、时间戳、密文、正文）
REVERTABLE: dict[str, list[str]] = {
    "entity": ["type", "name", "aliases", "summary", "attrs", "tags", "profile", "secret", "deleted_at"],
    "relation": ["src", "dst", "type", "book_id", "chapters", "years", "attrs", "deleted_at"],
    "chapter": ["volume", "no", "title", "outline", "hook", "requirements", "pov_entity", "target_words", "world_year", "deleted_at"],
    "book": ["name", "seq", "summary", "core", "theme", "main_line", "sub_lines", "writing_rules", "deleted_at"],
    "event": ["chapter_id", "title", "summary", "location_id", "seq", "deleted_at"],
    "foreshadow": ["title", "category", "importance", "description", "plant_note", "payoff_note", "tip", "book_id", "plant_chapter",
                   "due_chapter", "plant_event", "payoff_event", "status", "deleted_at"],
    "map_layer": ["name", "parent_id", "deleted_at"],
    "map_feature": ["entity_id", "kind", "coords", "chapters", "book_id", "style", "name", "label_pos", "deleted_at"],
    "outline_volume": ["seq", "name", "chapters", "map_note", "realm_note", "enemy_note", "goal", "hook", "deleted_at"],
    "outline_arc": ["chapters", "name", "summary", "deleted_at"],
}
NOISE = {"version", "updated_at", "created_at"}


async def _rec(c: AsyncConnection, w: uuid.UUID, hid: int) -> dict:
    r = await db.one(c, """SELECT h.id, h.tbl, h.row_id, h.op, h.before, h.after, h.batch_id, h.actor, h.at, u.username AS actor_name
                             FROM history h LEFT JOIN app_user u ON u.id = h.actor WHERE h.world_id = :w AND h.id = :id""", w=w, id=hid)
    if not r:
        raise not_found("历史记录")
    return r


def diff(before: dict | None, after: dict | None) -> list[dict]:
    b, a = before or {}, after or {}
    return [{"field": k, "before": b.get(k), "after": a.get(k), "changed": b.get(k) != a.get(k)} for k in sorted(set(b) | set(a))]


@router.get("/worlds/{w}/history")
async def list_history(w: uuid.UUID, tbl: str | None = None, row_id: str | None = None, batch: uuid.UUID | None = None,
                       limit: int = Query(50, ge=1, le=500), before_id: int | None = None, c: AsyncConnection = Depends(conn)):
    await world_role(c, w)
    where, p = ["h.world_id = :w"], {"w": w, "lim": limit}
    for col, v, n in (("h.tbl", tbl, "t"), ("h.row_id", row_id, "r"), ("h.batch_id", batch, "b")):
        if v is not None:
            where.append(f"{col} = :{n}")
            p[n] = v
    if before_id:
        where.append("h.id < :bid")
        p["bid"] = before_id
    rs = await db.rows(c, f"""SELECT h.id, h.tbl, h.row_id, h.op, h.before, h.after, h.batch_id, h.actor, h.at, u.username AS actor_name
                                FROM history h LEFT JOIN app_user u ON u.id = h.actor
                               WHERE {' AND '.join(where)} ORDER BY h.id DESC LIMIT :lim""", **p)
    for r in rs:
        r["changed_fields"] = [d["field"] for d in diff(r["before"], r["after"]) if d["changed"] and d["field"] not in NOISE] \
            if r["op"] == "U" else None
    return rs


@router.get("/worlds/{w}/history/{hid}")
async def get_history(w: uuid.UUID, hid: int, c: AsyncConnection = Depends(conn)):
    await world_role(c, w)
    r = await _rec(c, w, hid)
    r["diff"] = [d for d in diff(r["before"], r["after"]) if d["field"] not in NOISE]
    return r


class RevertIn(BaseModel):
    fields: list[str] = Field(min_length=1)
    version: int | None = None        # 也可用 If-Match 头


@router.post("/worlds/{w}/history/{hid}/revert")
async def revert(w: uuid.UUID, hid: int, body: RevertIn, if_match: str | None = None, version: int | None = None,
                 c: AsyncConnection = Depends(conn)):
    """把这条历史里的若干字段写回修改前的值。必须带当前版本（body.version / ?version / If-Match），版本不符 409。"""
    await require_role(c, w, "editor")
    r = await _rec(c, w, hid)
    cols = REVERTABLE.get(r["tbl"])
    if cols is None:
        raise bad_request(f"{r['tbl']} 不支持回滚")
    if r["op"] != "U" or not r["before"]:
        raise bad_request("只能回滚修改（U）类型的历史记录")
    bad = [f for f in body.fields if f not in cols]
    if bad:
        raise bad_request("这些字段不能回滚", fields=bad, allowed=cols)
    missing = [f for f in body.fields if f not in r["before"]]
    if missing:
        raise bad_request("历史记录里没有这些字段的旧值", fields=missing)
    ver = body.version if body.version is not None else (version if version is not None else crud.if_match(if_match))
    if ver is None:
        raise ApiError(428, "if_match_required", "回滚需要带当前版本号（version）")
    rid = uuid.UUID(r["row_id"])
    vals = {f: r["before"][f] for f in body.fields}
    if r["tbl"] == "entity":
        patch = {k: v for k, v in vals.items() if k != "deleted_at"}
        if "deleted_at" in vals:
            raise bad_request("要恢复已删除的设定请用回收站")
        return await ent_mod.update_entity(c, w, rid, ver, patch, validate=False)
    if r["tbl"] == "chapter":
        if "deleted_at" in vals:
            raise bad_request("要恢复已删除的章节请用回收站")
        return await ch_mod.update_chapter_meta(c, w, rid, ver, vals)
    # 其余表：表名、列名都来自上面的白名单；值由 jsonb_populate_record 按列类型转换（数组、区间、uuid 都能还原）
    sets = ", ".join(f"{f} = rec.{f}" for f in body.fields)
    row = await db.one(c, f"""UPDATE {r['tbl']} t SET {sets}
                                FROM jsonb_populate_record(NULL::{r['tbl']}, CAST(:j AS jsonb)) rec
                               WHERE t.id = :id AND t.world_id = :w AND t.version = :v RETURNING t.id""",
                       j=vals, id=rid, w=w, v=ver)
    if not row:
        cur = await db.one(c, f"SELECT * FROM {r['tbl']} WHERE id = :id AND world_id = :w", id=rid, w=w)
        if not cur:
            raise not_found("对象")
        raise conflict(crud.norm(cur))
    return crud.norm(await db.one(c, f"SELECT * FROM {r['tbl']} WHERE id = :id", id=rid))
