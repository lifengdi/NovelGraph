"""ws-gateway（18.1）：单进程、单 worker。

    uvicorn gateway.main:app --port 8001 --workers 1

- /worker/ws：本地 Worker 的 WebSocket（设备令牌鉴权）。维护 device → ws、user → devices。
- 一条直连数据库的连接 LISTEN ai_task_new / device_revoked / key_rotated；每 5 秒补扫 queued 任务。
- POST /api/v1/worlds/{w}/ai/ask、/ai/search-body：浏览器（会话 cookie + CSRF）发起，网关插入 ai_task 后用 SSE 转发 Worker 的密文，
  不落库。转发前校验 (task_id, attempt) 属于该设备且租约有效。
网关不持有任何特权：补扫和推送都是「以已连接设备所属用户的身份」查询，RLS 照常生效。
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any, AsyncIterator

import psycopg
from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app import db, deps, errors
from app.config import get_settings
from app.errors import ApiError
from app.routers.worker_api import CLAIMABLE

log = logging.getLogger("novelgraph.gateway")

SWEEP_SECONDS = 5
REPUSH_SECONDS = 30
PING_SECONDS = 30
SSE_MAX_SECONDS = 15 * 60
SSE_IDLE_PING = 15


@dataclass(eq=False)
class Conn:
    ws: WebSocket
    device_id: uuid.UUID
    user_id: uuid.UUID
    busy: bool = False
    version: str = ""
    pushed: dict[int, float] = field(default_factory=dict)
    last_touch: float = 0.0


class State:
    def __init__(self) -> None:
        self.devices: dict[uuid.UUID, Conn] = {}
        self.sse: dict[int, asyncio.Queue] = {}
        self.valid: dict[tuple[int, int, uuid.UUID], float] = {}

    def by_user(self, user_id: uuid.UUID) -> list[Conn]:
        return [c for c in self.devices.values() if c.user_id == user_id]


S = State()


# ---------------- 推送 ----------------
async def _send(conn: Conn, msg: dict) -> bool:
    try:
        await conn.ws.send_json(msg)
        return True
    except Exception:  # noqa: BLE001
        return False


async def push_tasks(user_id: uuid.UUID, only: int | None = None) -> None:
    """给某个用户已连接的设备推送它能领的 queued 任务（只推 id；Worker 收到后自己 /tasks/claim）。"""
    conns = S.by_user(user_id)
    if not conns:
        return
    async with db.tx("app", user_id) as c:
        rows = await db.rows(c, f"""SELECT t.id, t.kind, t.priority FROM ai_task t JOIN world w ON w.id = t.world_id
                                     WHERE t.status = 'queued' AND {CLAIMABLE} AND (CAST(:only AS bigint) IS NULL OR t.id = :only)
                                     ORDER BY t.priority, t.created_at LIMIT 20""", only=only)
    now = time.monotonic()
    for r in rows:
        for conn in conns:
            if conn.busy and r["priority"] > 1:     # 忙碌的设备只接问答（可抢占）
                continue
            if only is None and now - conn.pushed.get(r["id"], 0) < REPUSH_SECONDS:
                continue
            conn.pushed[r["id"]] = now
            await _send(conn, {"type": "task_available", "task_id": r["id"], "kind": r["kind"], "priority": r["priority"]})


async def push_task_everywhere(task_id: int) -> None:
    for uid in {c.user_id for c in S.devices.values()}:
        await push_tasks(uid, only=task_id)


async def handle_notify(channel: str, payload: str) -> None:
    if channel == "ai_task_new":
        await push_task_everywhere(int(payload))
    elif channel == "device_revoked":
        conn = S.devices.get(uuid.UUID(payload))
        if conn:
            await _send(conn, {"type": "revoked"})
            await conn.ws.close(code=4403)
    elif channel == "key_rotated":
        w = uuid.UUID(payload)
        for uid in {c.user_id for c in S.devices.values()}:
            async with db.tx("app", uid) as c:
                member = await db.scalar(c, "SELECT 1 FROM world_member WHERE world_id = :w AND user_id = app_uid()", w=w)
            if member:
                for conn in S.by_user(uid):
                    await _send(conn, {"type": "key_rotated", "world_id": str(w)})


def direct_dsn() -> str:
    s = get_settings()
    return (s.database_url_direct or s.database_url).replace("postgresql+psycopg://", "postgresql://")


async def listen_loop() -> None:
    while True:
        try:
            async with await psycopg.AsyncConnection.connect(direct_dsn(), autocommit=True) as conn:
                for ch in ("ai_task_new", "device_revoked", "key_rotated"):
                    await conn.execute(f"LISTEN {ch}")
                async for n in conn.notifies():
                    try:
                        await handle_notify(n.channel, n.payload)
                    except Exception:  # noqa: BLE001
                        log.exception("notify %s failed", n.channel)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            log.exception("listen connection lost; retrying")
            await asyncio.sleep(2)


async def sweep_loop() -> None:
    while True:
        await asyncio.sleep(SWEEP_SECONDS)
        try:
            for uid in {c.user_id for c in S.devices.values()}:
                await push_tasks(uid)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            log.exception("sweep failed")


@asynccontextmanager
async def lifespan(app: FastAPI):
    tasks = [asyncio.create_task(listen_loop()), asyncio.create_task(sweep_loop())]
    yield
    for t in tasks:
        t.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
    await db.dispose_all()


app = FastAPI(title="NovelGraph ws-gateway", version="1.0.0", lifespan=lifespan, docs_url=None, openapi_url=None, redoc_url=None)
errors.install(app)


@app.get("/api/health")
async def health():
    return {"status": "ok", "devices": len(S.devices), "streams": len(S.sse)}


# ---------------- Worker WebSocket ----------------
async def _lease_ok(conn: Conn, task_id: Any, attempt: Any) -> bool:
    if not isinstance(task_id, int) or not isinstance(attempt, int):
        return False
    key = (task_id, attempt, conn.device_id)
    if S.valid.get(key, 0) > time.monotonic():
        return True
    async with db.tx("app", conn.user_id) as c:
        ok = await db.scalar(c, """SELECT 1 FROM ai_task WHERE id = :id AND status = 'running' AND worker_id = :d
                                      AND attempts = :a AND lease_until > now()""", id=task_id, d=conn.device_id, a=attempt)
    if ok:
        S.valid[key] = time.monotonic() + 3
        if len(S.valid) > 2000:
            S.valid = {k: v for k, v in S.valid.items() if v > time.monotonic()}
    return bool(ok)


async def _forward(conn: Conn, msg: dict) -> None:
    t = msg.get("type")
    q = S.sse.get(msg.get("task_id"))
    if q is None or not await _lease_ok(conn, msg.get("task_id"), msg.get("attempt")):
        return      # 没人在听，或围栏不通过（旧 attempt 的迟到消息）：丢弃
    if t == "ask_chunk":
        q.put_nowait(("chunk", {"seq": msg.get("seq"), "cipher": msg.get("cipher"), "nonce": msg.get("nonce")}))
    elif t == "ask_done":
        q.put_nowait(("done", {"sources": msg.get("sources", [])}))
    elif t == "ask_error":
        q.put_nowait(("error", {"error": msg.get("error", "")}))
    elif t == "search_result":
        q.put_nowait(("result", {"cipher": msg.get("cipher"), "nonce": msg.get("nonce")}))


async def _touch(conn: Conn) -> None:
    conn.last_touch = time.monotonic()
    async with db.tx("auth", conn.user_id) as c:
        await db.execute(c, "UPDATE device_token SET last_seen = now() WHERE id = :id AND revoked_at IS NULL", id=conn.device_id)


async def _pinger(conn: Conn) -> None:
    while True:
        await asyncio.sleep(PING_SECONDS)
        if not await _send(conn, {"type": "ping"}):
            return
        try:
            await _touch(conn)
        except Exception:  # noqa: BLE001
            log.exception("touch failed")


@app.websocket("/worker/ws")
async def worker_ws(ws: WebSocket):
    try:
        d = await deps.device(authorization=ws.headers.get("authorization", ""))
    except ApiError:
        await ws.close(code=4401)
        return
    if "tasks" not in d.scopes:
        await ws.close(code=4403)
        return
    await ws.accept()
    conn = Conn(ws, d.id, d.user_id)
    old = S.devices.get(d.id)
    if old:      # 同一设备重连：踢掉旧连接
        await _send(old, {"type": "replaced"})
        try:
            await old.ws.close(code=4409)
        except Exception:  # noqa: BLE001
            pass
    S.devices[d.id] = conn
    ping = asyncio.create_task(_pinger(conn))
    try:
        await push_tasks(d.user_id)
        while True:
            msg = await ws.receive_json()
            t = msg.get("type") if isinstance(msg, dict) else None
            if t == "hello":
                conn.busy, conn.version = bool(msg.get("busy")), str(msg.get("version", ""))
                await _touch(conn)
                await push_tasks(d.user_id)
            elif t == "pong":
                continue
            elif t == "busy":
                conn.busy = bool(msg.get("busy"))
            elif t in ("ask_chunk", "ask_done", "ask_error", "search_result"):
                await _forward(conn, msg)
    except WebSocketDisconnect:
        pass
    except Exception:  # noqa: BLE001
        log.exception("ws error")
    finally:
        ping.cancel()
        if S.devices.get(d.id) is conn:
            del S.devices[d.id]


# ---------------- 浏览器 SSE ----------------
class AskIn(BaseModel):
    task_id: int
    cipher: str
    nonce: str
    key_version: int
    scope: str = Field("book", pattern="^(book|world)$")
    book_id: uuid.UUID | None = None
    max_chapter: int | None = Field(None, ge=0)


def _sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


async def _browser_principal(request: Request) -> deps.Principal:
    """与 App 相同的会话 + CSRF + 两步验证检查（复用 app.deps）。"""
    p = await deps.session_any(request)
    if p.stage != "full":
        raise ApiError(401, "mfa_required", "请先完成两步验证")
    return p


async def _start_task(request: Request, w: uuid.UUID, body: AskIn, kind: str, limit: int | None) -> StreamingResponse:
    p = await _browser_principal(request)
    if limit:
        deps.rate_limit(f"ask:{p.user_id}", limit)
    q: asyncio.Queue = asyncio.Queue()
    if body.task_id in S.sse:
        raise ApiError(409, "duplicate", "任务 id 已在使用")
    S.sse[body.task_id] = q       # 先登记再插入，避免 Worker 响应得比订阅快
    try:
        async with db.tx("app", p.user_id) as c:
            role = await db.scalar(c, "SELECT role FROM world_member WHERE world_id = :w AND user_id = app_uid()", w=w)
            if not role:
                raise errors.not_found("世界")
            wd = await db.one(c, "SELECT key_version, rotation FROM world WHERE id = :w", w=w)
            expect = int((wd["rotation"] or {}).get("to_version") or wd["key_version"])
            if body.key_version != expect:
                raise ApiError(409, "key_version", f"密钥版本应为 {expect}", {"expected": expect})
            reserved = await db.scalar(c, "SELECT pg_sequence_last_value('ai_task_id_seq'::regclass)")
            if reserved is None or body.task_id > reserved or body.task_id < 1:
                raise ApiError(422, "invalid", "task_id 必须先经 /ai/tasks/reserve 申请")
            payload = {"cipher": body.cipher, "nonce": body.nonce, "key_version": body.key_version, "scope": body.scope,
                       "book_id": str(body.book_id) if body.book_id else None, "max_chapter": body.max_chapter}
            await db.execute(c, """INSERT INTO ai_task (id, world_id, kind, payload, priority, created_by)
                                   VALUES (:id, :w, :k, CAST(:p AS jsonb), 1, :u)""",
                             id=body.task_id, w=w, k=kind, p=payload, u=p.user_id)
            await db.execute(c, "SELECT pg_notify('ai_task_new', :id)", id=str(body.task_id))
    except BaseException:
        S.sse.pop(body.task_id, None)
        raise
    online = bool(S.by_user(p.user_id))

    async def gen() -> AsyncIterator[str]:
        started = time.monotonic()
        try:
            yield _sse("queued", {"task_id": body.task_id})
            if not online:
                yield _sse("no_device", {"message": "你的本地 AI 设备未在线"})
            while True:
                if time.monotonic() - started > SSE_MAX_SECONDS:
                    yield _sse("error", {"error": "timeout"})
                    return
                try:
                    ev, data = await asyncio.wait_for(q.get(), SSE_IDLE_PING)
                except asyncio.TimeoutError:
                    yield ": ping\n\n"
                    continue
                yield _sse(ev, data)
                if ev in ("done", "error", "result"):
                    return
        finally:
            S.sse.pop(body.task_id, None)      # 客户端断开或结束：取消订阅

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


@app.post("/api/v1/worlds/{w}/ai/ask")
async def ask(w: uuid.UUID, body: AskIn, request: Request):
    return await _start_task(request, w, body, "ask", get_settings().ask_rate_per_minute)


@app.post("/api/v1/worlds/{w}/ai/search-body")
async def search_body(w: uuid.UUID, body: AskIn, request: Request):
    return await _start_task(request, w, body, "search_body", None)
