"""站内通知（16.7）：未读优先、分页；标记已读。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncConnection

from .. import db
from ..deps import conn
from ..errors import bad_request

router = APIRouter(tags=["notifications"])


@router.get("/notifications")
async def list_notifications(limit: int = Query(50, ge=1, le=500), offset: int = Query(0, ge=0), unread: bool = False,
                             world: str | None = None, c: AsyncConnection = Depends(conn)):
    """未读排在前面，同组内按时间倒序。RLS 保证只看得到自己的。"""
    where = ["user_id = app_uid()"]
    p: dict = {"lim": limit, "off": offset}
    if unread:
        where.append("read_at IS NULL")
    if world:
        where.append("world_id = CAST(:w AS uuid)")
        p["w"] = world
    items = await db.rows(c, f"""SELECT id, world_id, kind, title, link, read_at, created_at FROM notification
                                  WHERE {' AND '.join(where)}
                                  ORDER BY (read_at IS NOT NULL), created_at DESC, id DESC LIMIT :lim OFFSET :off""", **p)
    total = await db.scalar(c, f"SELECT count(*) FROM notification WHERE {' AND '.join(where)}", **{k: v for k, v in p.items() if k in ("w",)})
    unread_n = await db.scalar(c, "SELECT count(*) FROM notification WHERE user_id = app_uid() AND read_at IS NULL")
    return {"items": items, "total": total, "unread": unread_n}


class ReadIn(BaseModel):
    ids: list[int] | None = None
    all: bool = False


@router.post("/notifications/read")
async def mark_read(body: ReadIn, c: AsyncConnection = Depends(conn)):
    if not body.all and not body.ids:
        raise bad_request("需要 ids 或 all=true")
    if body.all:
        n = await db.execute(c, "UPDATE notification SET read_at = now() WHERE user_id = app_uid() AND read_at IS NULL")
    else:
        n = await db.execute(c, """UPDATE notification SET read_at = now() WHERE user_id = app_uid() AND read_at IS NULL
                                      AND id = ANY(CAST(:ids AS bigint[]))""", ids="{" + ",".join(str(int(i)) for i in body.ids) + "}")
    return {"updated": n, "unread": await db.scalar(c, "SELECT count(*) FROM notification WHERE user_id = app_uid() AND read_at IS NULL")}
