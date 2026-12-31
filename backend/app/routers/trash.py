"""回收站（16.6）：30 天内软删除的书、实体、关系、章节、伏笔、地图要素；可恢复，owner 可彻底删除。

删书时书里的章节一起进回收站（deleted_at 与书相同）：列表里只显示书（说明里带章数），不逐章列出；恢复书时一起恢复。
"""
from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, Request
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection

from .. import db, storage
from ..deps import client_ip, conn, require_role, world_role
from ..errors import ApiError, not_found
from . import books as book_mod
from . import chapters as ch_mod
from . import entities as ent_mod
from . import foreshadows as fs_mod
from . import maps as map_mod
from . import relations as rel_mod

router = APIRouter(tags=["trash"])

RETENTION_DAYS = 30

# kind → (表, 标签 SQL, 说明 SQL)
KINDS: dict[str, tuple[str, str, str]] = {
    "book": ("book", "t.name", "(SELECT count(*) FROM chapter c WHERE c.book_id = t.id AND c.deleted_at = t.deleted_at) || ' 章随书删除'"),
    "entity": ("entity", "t.name", "t.type"),
    "relation": ("relation", "(SELECT s.name FROM entity s WHERE s.id = t.src) || ' —' || t.type || '→ ' || (SELECT d.name FROM entity d WHERE d.id = t.dst)", "t.type"),
    "chapter": ("chapter", "'第' || t.no || '章 ' || coalesce(t.title, '')", "NULL"),
    "foreshadow": ("foreshadow", "t.title", "t.status"),
    "map_feature": ("map_feature", "coalesce(t.name, t.kind)", "t.kind"),
}


# 跟着书一起删的章节不单独列出（恢复书时一起回来）
_HIDE = {"chapter": "AND NOT EXISTS (SELECT 1 FROM book b WHERE b.id = t.book_id AND b.deleted_at = t.deleted_at)"}


def _kind(kind: str) -> tuple[str, str, str]:
    if kind not in KINDS:
        raise not_found("回收站类别")
    return KINDS[kind]


@router.get("/worlds/{w}/trash")
async def list_trash(w: uuid.UUID, kind: str | None = None, c: AsyncConnection = Depends(conn)):
    await world_role(c, w)
    out: list[dict[str, Any]] = []
    for k, (table, label, note) in KINDS.items():
        if kind and kind != k:
            continue
        rs = await db.rows(c, f"""SELECT :k AS kind, t.id, {label} AS label, {note} AS note, t.deleted_at,
                                         ceil(extract(epoch FROM (t.deleted_at + make_interval(days => :d) - now())) / 86400)::int AS days_left
                                    FROM {table} t WHERE t.world_id = :w AND t.deleted_at IS NOT NULL
                                     AND t.deleted_at > now() - make_interval(days => :d) {_HIDE.get(k, '')}
                                   ORDER BY t.deleted_at DESC LIMIT 500""", k=k, w=w, d=RETENTION_DAYS)
        out.extend(rs)
    out.sort(key=lambda r: r["deleted_at"], reverse=True)
    return out


@router.post("/worlds/{w}/trash/{kind}/{rid}/restore")
async def restore(w: uuid.UUID, kind: str, rid: uuid.UUID, c: AsyncConnection = Depends(conn)):
    await require_role(c, w, "editor")
    _kind(kind)
    if not await db.scalar(c, f"SELECT 1 FROM {KINDS[kind][0]} WHERE id = :id AND world_id = :w AND deleted_at IS NOT NULL "
                              f"AND deleted_at > now() - make_interval(days => :d)", id=rid, w=w, d=RETENTION_DAYS):
        raise not_found("回收站里的对象")
    if kind == "book":
        r = await book_mod.restore_book_row(c, w, rid)
    elif kind == "entity":
        r = await ent_mod.restore_entity(w, rid, c)
    elif kind == "relation":
        r = await rel_mod.restore_relation(w, rid, c)
    elif kind == "chapter":
        r = await ch_mod.restore_chapter_row(c, w, rid)
    elif kind == "foreshadow":
        r = await fs_mod.restore_foreshadow(w, rid, c)
    else:
        r = await map_mod.restore_feature(w, rid, c)
    return {"kind": kind, "id": str(rid), "restored": True, "object": r}


# 彻底删除前先清掉的"派生/附属"数据（没有独立意义，不算被引用）
_CHILDREN = {
    "entity": ["DELETE FROM entity_embedding WHERE entity_id = :id"],
    "chapter": ["DELETE FROM chapter_para_hash WHERE chapter_id = :id", "DELETE FROM chapter_revision WHERE chapter_id = :id"],
    "foreshadow": ["DELETE FROM foreshadow_entity WHERE foreshadow_id = :id", "DELETE FROM foreshadow_step WHERE foreshadow_id = :id"],
}


@router.delete("/worlds/{w}/trash/{kind}/{rid}")
async def purge(w: uuid.UUID, kind: str, rid: uuid.UUID, request: Request, c: AsyncConnection = Depends(conn)):
    """owner 彻底删除，不可恢复。被别的对象引用时返回 409 并说明引用来自哪里。"""
    await require_role(c, w, "owner")
    table = _kind(kind)[0]
    if not await db.scalar(c, f"SELECT 1 FROM {table} WHERE id = :id AND world_id = :w AND deleted_at IS NOT NULL", id=rid, w=w):
        raise not_found("回收站里的对象（只能彻底删除已在回收站的对象）")
    if kind == "book":
        n = await db.scalar(c, "SELECT count(*) FROM chapter WHERE book_id = :id", id=rid)
        if n:
            raise ApiError(409, "referenced", f"这本书里还有 {n} 章，到期（{RETENTION_DAYS} 天）后会连同章节自动彻底删除；"
                                              "要现在就删，先恢复这本书，删掉章节后再删书", {"referenced_by": "chapter", "chapters": n})
    try:
        async with c.begin_nested():                  # 失败时只回滚这一段，请求事务继续可用
            for sql in _CHILDREN.get(kind, []):
                await db.execute(c, sql, id=rid)
            n = await db.execute(c, f"DELETE FROM {table} WHERE id = :id AND world_id = :w", id=rid, w=w)
            if not n:
                raise ApiError(403, "forbidden", "没有权限彻底删除")
    except IntegrityError as e:
        diag = getattr(getattr(e, "orig", None), "diag", None)
        refby = getattr(diag, "table_name", None) or "其他对象"
        raise ApiError(409, "referenced", f"还有「{refby}」引用着它，先处理这些引用（或先彻底删除它们）再删除",
                       {"referenced_by": refby, "constraint": getattr(diag, "constraint_name", None)})
    await db.execute(c, "SELECT audit(:a, :t, CAST(:ip AS inet))", a="trash.purge", t=f"{w}:{kind}:{rid}", ip=client_ip(request))
    return {"ok": True}
