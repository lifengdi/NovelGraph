"""AI 任务队列、建议审核、问答历史（7、18.2、18.4；前缀 /worlds/{w}/ai）。

问答与正文检索的 SSE 入口（/ai/ask、/ai/search-body）在 gateway/main.py（独立进程）；这里只有取消等管理接口。
"""
from __future__ import annotations

import base64
import uuid
from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncConnection

from .. import db
from ..deps import Principal, conn, principal, require_role, world_role
from ..errors import ApiError, bad_request, not_found
from ..services import apply as ap
from ..services import sync_apply as sa

router = APIRouter(prefix="/worlds/{w}/ai", tags=["ai"])

# DEVPLAN 第 5 节：任务类型 → 默认优先级（ask / search_body 由网关创建，不在这里提交）
PRIORITY = {"sync_chapter": 3, "extract_entities": 9, "extract_relations": 9, "classify": 7, "summarize": 8, "soft_conflict": 8,
            "ooc_check": 8, "dedup": 7, "embed_entities": 6, "embed_body": 6, "export_full": 5}


def _b64(s: str, what: str) -> bytes:
    try:
        return base64.b64decode(s, validate=True)
    except Exception:  # noqa: BLE001
        raise bad_request(f"{what} 不是合法的 base64") from None


# ---------------- 任务 ----------------
@router.post("/tasks/reserve")
async def reserve_task_id(w: uuid.UUID, c: AsyncConnection = Depends(conn)):
    """浏览器先拿 id 再加密（AAD 含 task_id，crypto.md）。"""
    await world_role(c, w)
    return {"task_id": await db.scalar(c, "SELECT nextval('ai_task_id_seq')")}


class TaskIn(BaseModel):
    kind: str
    payload: dict[str, Any] = {}
    dedup_key: str | None = Field(None, max_length=200)
    priority: int | None = Field(None, ge=1, le=10)


@router.post("/tasks")
async def submit_task(w: uuid.UUID, body: TaskIn, p: Principal = Depends(principal), c: AsyncConnection = Depends(conn)):
    if body.kind not in PRIORITY:
        raise bad_request("不支持的任务类型（问答与正文检索走 /ai/ask、/ai/search-body）", allowed=sorted(PRIORITY))
    await require_role(c, w, "editor")
    prio = body.priority or PRIORITY[body.kind]
    row = await db.one(c, """INSERT INTO ai_task (world_id, kind, payload, priority, dedup_key, created_by)
                             VALUES (:w, :k, CAST(:p AS jsonb), :pr, :d, :u)
                             ON CONFLICT (dedup_key) WHERE status IN ('queued','running') DO NOTHING RETURNING id""",
                       w=w, k=body.kind, p=body.payload, pr=prio, d=body.dedup_key, u=p.user_id)
    if not row:    # 同 dedup_key 的任务还在排队或运行
        old = await db.scalar(c, "SELECT id FROM ai_task WHERE dedup_key = :d AND status IN ('queued','running')", d=body.dedup_key)
        return {"id": old, "deduped": True}
    await db.execute(c, "SELECT pg_notify('ai_task_new', :id)", id=str(row["id"]))
    return {"id": row["id"], "deduped": False}


@router.get("/tasks")
async def list_tasks(w: uuid.UUID, kind: str | None = None, status: str | None = None, limit: int = Query(50, ge=1, le=500),
                     after: int | None = None, c: AsyncConnection = Depends(conn)):
    await world_role(c, w)
    return await db.rows(c, """
        SELECT t.id, t.kind, t.status, t.priority, t.attempts, t.max_attempts, t.lease_until, t.worker_id, t.error, t.dedup_key,
               t.created_by, t.created_at, t.finished_at, (t.payload - 'cipher' - 'nonce') AS payload,
               (SELECT count(*) FROM ai_suggestion s WHERE s.task_id = t.id AND s.status = 'pending') AS n_pending
          FROM ai_task t
         WHERE t.world_id = :w AND (CAST(:k AS text) IS NULL OR t.kind = :k) AND (CAST(:s AS text) IS NULL OR t.status = :s)
               AND (CAST(:a AS bigint) IS NULL OR t.id < :a)
         ORDER BY t.id DESC LIMIT :lim""", w=w, k=kind, s=status, a=after, lim=limit)


@router.post("/tasks/{tid}/cancel")
async def cancel_task(w: uuid.UUID, tid: int, c: AsyncConnection = Depends(conn)):
    await world_role(c, w)
    n = await db.execute(c, """UPDATE ai_task SET status = 'cancelled', lease_until = NULL, finished_at = now()
                                WHERE id = :id AND world_id = :w AND status IN ('queued','running')""", id=tid, w=w)
    if not n:
        if not await db.scalar(c, "SELECT 1 FROM ai_task WHERE id = :id AND world_id = :w", id=tid, w=w):
            raise not_found("任务")
        raise ApiError(409, "invalid_state", "任务已经结束，不能取消")
    return {"ok": True}


@router.post("/tasks/{tid}/retry")
async def retry_task(w: uuid.UUID, tid: int, c: AsyncConnection = Depends(conn)):
    await require_role(c, w, "editor")
    row = await db.one(c, """UPDATE ai_task SET status = 'queued', attempts = 0, error = NULL, lease_until = NULL, worker_id = NULL,
                                    finished_at = NULL
                              WHERE id = :id AND world_id = :w AND status IN ('failed','dead','cancelled')
                                AND kind NOT IN ('ask','search_body') RETURNING id""", id=tid, w=w)
    if not row:
        if not await db.scalar(c, "SELECT 1 FROM ai_task WHERE id = :id AND world_id = :w", id=tid, w=w):
            raise not_found("任务")
        raise ApiError(409, "invalid_state", "只有失败、放弃或已取消的批量任务可以重试")
    await db.execute(c, "SELECT pg_notify('ai_task_new', :id)", id=str(tid))
    return {"ok": True}


# ---------------- 建议 ----------------
@router.get("/suggestions")
async def list_suggestions(w: uuid.UUID, status: str | None = "pending", kind: str | None = None, task: int | None = None,
                           chapter: uuid.UUID | None = None, limit: int = Query(100, ge=1, le=500), after: int | None = None,
                           c: AsyncConnection = Depends(conn)):
    await world_role(c, w)
    rows = await db.rows(c, """
        SELECT id, task_id, attempt, seq, kind, target, base_versions, evidence, confidence, status, decided_by, decided_at
          FROM ai_suggestion
         WHERE world_id = :w AND (CAST(:s AS text) IS NULL OR status = :s) AND (CAST(:k AS text) IS NULL OR kind = :k)
               AND (CAST(:t AS bigint) IS NULL OR task_id = :t)
               AND (CAST(:c AS text) IS NULL OR evidence->>'chapter_id' = :c) AND (CAST(:a AS bigint) IS NULL OR id > :a)
         ORDER BY id LIMIT :lim""", w=w, s=status, k=kind, t=task, c=str(chapter) if chapter else None, a=after, lim=limit)
    settings = await sa.world_settings(c, w)
    for r in rows:
        r["high_risk"] = ap.high_risk(r["kind"], r["target"] or {}, settings)
    return rows


class AcceptIn(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=500)
    chapter_id: uuid.UUID | None = None


class RejectIn(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=500)


@router.post("/suggestions/accept")
async def accept_many(w: uuid.UUID, body: AcceptIn, p: Principal = Depends(principal), c: AsyncConnection = Depends(conn)):
    """批量采纳：逐条返回结果（版本冲突的条目 ok=false、code=version_conflict），其余照常写入。"""
    await require_role(c, w, "editor")
    return await sa.accept_suggestions(c, w, p.user_id, body.ids, chapter_id=body.chapter_id)


@router.post("/suggestions/reject")
async def reject_many(w: uuid.UUID, body: RejectIn, p: Principal = Depends(principal), c: AsyncConnection = Depends(conn)):
    await require_role(c, w, "editor")
    n = await db.execute(c, """UPDATE ai_suggestion SET status = 'rejected', decided_by = :u, decided_at = now()
                                WHERE world_id = :w AND status = 'pending'
                                  AND id IN (SELECT CAST(jsonb_array_elements_text(CAST(:ids AS jsonb)) AS bigint))""",
                         u=p.user_id, w=w, ids=body.ids)
    return {"rejected": n}


@router.post("/suggestions/{sid}/accept")
async def accept_one(w: uuid.UUID, sid: int, p: Principal = Depends(principal), c: AsyncConnection = Depends(conn)):
    """单条采纳；base_versions 不符返回 409（R26）。"""
    await require_role(c, w, "editor")
    r = await sa.accept_suggestions(c, w, p.user_id, [sid], strict=True)
    return {"batch_id": r["batch_id"], **r["results"][0]}


@router.post("/suggestions/{sid}/reject")
async def reject_one(w: uuid.UUID, sid: int, p: Principal = Depends(principal), c: AsyncConnection = Depends(conn)):
    await require_role(c, w, "editor")
    n = await db.execute(c, """UPDATE ai_suggestion SET status = 'rejected', decided_by = :u, decided_at = now()
                                WHERE id = :id AND world_id = :w AND status = 'pending'""", u=p.user_id, id=sid, w=w)
    if not n:
        raise ApiError(409, "invalid_state", "建议不存在或已处理")
    return {"ok": True}


# ---------------- 设备在线 ----------------
@router.get("/devices/online")
async def devices_online(w: uuid.UUID, p: Principal = Depends(principal)):
    """提问者自己的设备有没有在线（K15）：last_seen 在 2 分钟内。网关每 30 秒会为已连接的设备刷新 last_seen。"""
    async with db.tx("app", p.user_id) as c:
        await world_role(c, w)
    async with db.tx("auth", p.user_id) as c:
        rs = await db.rows(c, """SELECT id, name, last_seen FROM device_token
                                  WHERE user_id = :u AND revoked_at IS NULL AND 'tasks' = ANY(scopes)
                                    AND last_seen > now() - interval '2 minutes' ORDER BY last_seen DESC""", u=p.user_id)
    return {"online": bool(rs), "devices": rs}


# ---------------- 问答历史（只存密文）----------------
class ConversationIn(BaseModel):
    id: uuid.UUID | None = None     # AAD 含会话 id（crypto.md），由浏览器先生成
    cipher: str
    nonce: str
    key_version: int


@router.post("/conversations")
async def create_conversation(w: uuid.UUID, body: ConversationIn, p: Principal = Depends(principal), c: AsyncConnection = Depends(conn)):
    await world_role(c, w)
    cid = body.id or uuid.uuid4()
    await db.execute(c, """INSERT INTO ai_conversation (id, world_id, user_id, cipher, nonce, key_version)
                           VALUES (:id, :w, :u, :c, :n, :kv)""",
                     id=cid, w=w, u=p.user_id, c=_b64(body.cipher, "cipher"), n=_b64(body.nonce, "nonce"), kv=body.key_version)
    return {"id": str(cid)}


@router.get("/conversations")
async def list_conversations(w: uuid.UUID, limit: int = Query(50, ge=1, le=200), c: AsyncConnection = Depends(conn)):
    await world_role(c, w)
    rs = await db.rows(c, """SELECT id, encode(cipher, 'base64') AS cipher, encode(nonce, 'base64') AS nonce, key_version, created_at
                               FROM ai_conversation WHERE world_id = :w AND user_id = app_uid() ORDER BY created_at DESC LIMIT :l""",
                       w=w, l=limit)
    for r in rs:     # encode(…, 'base64') 每 76 字符换行
        r["cipher"], r["nonce"] = r["cipher"].replace("\n", ""), r["nonce"].replace("\n", "")
    return rs


@router.delete("/conversations/{cid}")
async def delete_conversation(w: uuid.UUID, cid: uuid.UUID, c: AsyncConnection = Depends(conn)):
    n = await db.execute(c, "DELETE FROM ai_conversation WHERE id = :id AND world_id = :w AND user_id = app_uid()", id=cid, w=w)
    if not n:
        raise not_found("会话")
    return {"ok": True}
