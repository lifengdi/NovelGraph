"""保存章节后同步设定（7.7）与同步批次（R27）。"""
from __future__ import annotations

import uuid
from typing import Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncConnection

from .. import db
from ..deps import Principal, conn, principal, require_role, world_role
from ..errors import not_found
from ..services import sync_apply as sa

router = APIRouter(tags=["sync"])


class SyncIn(BaseModel):
    changed_paras: list[int] = Field(default_factory=list, max_length=2000)
    mode: Literal["off", "review", "auto"] | None = None    # 只能比世界设置更保守，不能更激进


_RANK = {"off": 0, "review": 1, "auto": 2}


@router.post("/worlds/{w}/chapters/{cid}/sync")
async def sync_chapter(w: uuid.UUID, cid: uuid.UUID, body: SyncIn, p: Principal = Depends(principal),
                       c: AsyncConnection = Depends(conn)):
    await require_role(c, w, "editor")
    if not await db.scalar(c, "SELECT 1 FROM chapter WHERE id = :c AND world_id = :w AND deleted_at IS NULL", c=cid, w=w):
        raise not_found("章节")
    world_mode = ((await sa.world_settings(c, w)).get("sync") or {}).get("mode", "review")
    mode = world_mode if body.mode is None or _RANK[body.mode] > _RANK[world_mode] else body.mode
    if mode == "off" or not body.changed_paras:
        return {"task_id": None, "mode": mode, "skipped": True}
    paras = sorted(set(body.changed_paras))
    key = f"sync:{cid}:{','.join(map(str, paras))}:{mode}"
    row = await db.one(c, """INSERT INTO ai_task (world_id, kind, payload, priority, dedup_key, created_by)
                             VALUES (:w, 'sync_chapter', CAST(:p AS jsonb), 3, :d, :u)
                             ON CONFLICT (dedup_key) WHERE status IN ('queued','running') DO NOTHING RETURNING id""",
                       w=w, p={"chapter_id": str(cid), "paras": paras, "mode": mode}, d=key, u=p.user_id)
    if not row:
        old = await db.scalar(c, "SELECT id FROM ai_task WHERE dedup_key = :d AND status IN ('queued','running')", d=key)
        return {"task_id": old, "mode": mode, "deduped": True}
    await db.execute(c, "SELECT pg_notify('ai_task_new', :id)", id=str(row["id"]))
    return {"task_id": row["id"], "mode": mode, "deduped": False}


@router.get("/worlds/{w}/sync-batches")
async def list_batches(w: uuid.UUID, chapter: uuid.UUID | None = None, limit: int = Query(50, ge=1, le=200),
                       c: AsyncConnection = Depends(conn)):
    await world_role(c, w)
    return await db.rows(c, """SELECT b.id, b.chapter_id, b.mode, b.n_changes, b.created_by, u.username AS created_by_name,
                                      b.created_at, b.undone_at
                                 FROM sync_batch b LEFT JOIN app_user u ON u.id = b.created_by
                                WHERE b.world_id = :w AND (CAST(:c AS uuid) IS NULL OR b.chapter_id = :c)
                                ORDER BY b.created_at DESC LIMIT :l""", w=w, c=chapter, l=limit)


@router.get("/worlds/{w}/sync-batches/{bid}")
async def get_batch(w: uuid.UUID, bid: uuid.UUID, c: AsyncConnection = Depends(conn)):
    await world_role(c, w)
    b = await db.one(c, """SELECT b.id, b.chapter_id, b.mode, b.n_changes, b.created_by, u.username AS created_by_name, b.created_at, b.undone_at
                             FROM sync_batch b LEFT JOIN app_user u ON u.id = b.created_by WHERE b.id = :b AND b.world_id = :w""", b=bid, w=w)
    if not b:
        raise not_found("同步批次")
    b["changes"] = await db.rows(c, "SELECT id, tbl, row_id, op, before, after, at FROM history WHERE batch_id = :b ORDER BY id", b=bid)
    return b


@router.post("/worlds/{w}/sync-batches/{bid}/undo")
async def undo(w: uuid.UUID, bid: uuid.UUID, force: bool = False, p: Principal = Depends(principal),
               c: AsyncConnection = Depends(conn)):
    """editor 只能撤自己的批次，owner 可撤任何批次；目标之后被改过返回 409 + 冲突清单，?force=true 跳过冲突项。"""
    await require_role(c, w, "editor")
    return await sa.undo_batch(c, w, bid, p.user_id, force=force)


# 不带世界前缀的别名（任务说明里的路径）：世界由批次本身决定，RLS 保证只能看到自己的世界
async def _batch_world(c: AsyncConnection, bid: uuid.UUID) -> uuid.UUID:
    w = await db.scalar(c, "SELECT world_id FROM sync_batch WHERE id = :b", b=bid)
    if not w:
        raise not_found("同步批次")
    return w


@router.get("/sync-batches/{bid}")
async def get_batch_short(bid: uuid.UUID, c: AsyncConnection = Depends(conn)):
    return await get_batch(await _batch_world(c, bid), bid, c)


@router.post("/sync-batches/{bid}/undo")
async def undo_short(bid: uuid.UUID, force: bool = False, p: Principal = Depends(principal), c: AsyncConnection = Depends(conn)):
    return await undo(await _batch_world(c, bid), bid, force, p, c)
