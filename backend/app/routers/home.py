"""首页仪表盘：书目、统计、最近修改、未处理违规、待审核 AI 建议。"""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncConnection

from .. import crud, db
from ..deps import conn, world_role
from ..errors import not_found

router = APIRouter(tags=["home"])

LABEL = {"entity": "name", "chapter": "title", "book": "name", "foreshadow": "title", "event": "title", "map_layer": "name",
         "map_feature": "name", "outline_volume": "name", "outline_arc": "name"}


@router.get("/worlds/{w}/dashboard")
async def dashboard(w: uuid.UUID, c: AsyncConnection = Depends(conn)):
    role = await world_role(c, w)
    world = await db.one(c, "SELECT id, name, description, genre, encrypt_body, key_version, rotation_required FROM world WHERE id = :w", w=w)
    if not world:
        raise not_found("世界")
    books = await db.rows(c, """
        SELECT b.id, b.name, b.seq, b.summary, count(ch.id) AS n_chapters, coalesce(sum(ch.word_count), 0)::int AS words,
               max(ch.updated_at) AS last_edited
          FROM book b LEFT JOIN chapter ch ON ch.book_id = b.id AND ch.deleted_at IS NULL
         WHERE b.world_id = :w AND b.deleted_at IS NULL GROUP BY b.id ORDER BY b.seq, b.created_at""", w=w)
    by_type = {r["type"]: r["n"] for r in await db.rows(
        c, "SELECT type, count(*) AS n FROM entity WHERE world_id = :w AND deleted_at IS NULL GROUP BY type ORDER BY n DESC", w=w)}
    totals = await db.one(c, """SELECT count(*) AS chapters, coalesce(sum(word_count), 0)::int AS words FROM chapter
                                 WHERE world_id = :w AND deleted_at IS NULL""", w=w)
    n_rel = await db.scalar(c, "SELECT count(*) FROM relation WHERE world_id = :w AND deleted_at IS NULL", w=w)
    recent = await db.rows(c, """SELECT h.id, h.tbl, h.row_id, h.op, h.at, h.actor, u.username AS actor_name,
                                        coalesce(h.after, h.before) AS snap
                                   FROM history h LEFT JOIN app_user u ON u.id = h.actor
                                  WHERE h.world_id = :w AND h.tbl NOT IN ('world', 'rule', 'world_key', 'sync_batch') ORDER BY h.id DESC LIMIT 20""", w=w)
    for r in recent:
        snap = r.pop("snap") or {}
        r["label"] = snap.get(LABEL.get(r["tbl"], ""), None)
    violations = await db.scalar(c, "SELECT count(*) FROM rule_violation WHERE world_id = :w AND status = 'open'", w=w)
    suggestions = await db.scalar(c, "SELECT count(*) FROM ai_suggestion WHERE world_id = :w AND status = 'pending'", w=w)
    fs = {r["status"]: r["n"] for r in await db.rows(
        c, "SELECT status, count(*) AS n FROM foreshadow WHERE world_id = :w AND deleted_at IS NULL GROUP BY status", w=w)}
    queued = await db.scalar(c, "SELECT count(*) FROM ai_task WHERE world_id = :w AND status IN ('queued','running')", w=w)
    batches = await db.rows(c, """SELECT b.id, b.chapter_id, b.mode, b.n_changes, b.created_at, b.undone_at, u.username AS created_by_name
                                    FROM sync_batch b LEFT JOIN app_user u ON u.id = b.created_by
                                   WHERE b.world_id = :w ORDER BY b.created_at DESC LIMIT 5""", w=w)
    return {"world": crud.norm(world), "role": role, "books": [crud.norm(b) for b in books],
            "stats": {"entities_by_type": by_type, "entities": sum(by_type.values()), "relations": n_rel,
                      "chapters": totals["chapters"], "words": totals["words"], "books": len(books)},
            "recent": recent, "open_violations": violations, "pending_suggestions": suggestions,
            "foreshadows": {"open": fs.get("open", 0), "paid": fs.get("paid", 0)}, "queued_tasks": queued, "sync_batches": batches}
