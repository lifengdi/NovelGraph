"""请求依赖：会话、CSRF、业务事务、世界角色、设备令牌。"""
from __future__ import annotations

import time
import uuid
from collections import defaultdict, deque
from dataclasses import dataclass
from typing import AsyncIterator

from fastapi import Depends, Header, Request
from sqlalchemy.ext.asyncio import AsyncConnection

from . import db
from .errors import ApiError, forbidden, not_found
from .config import get_settings
from .security import consteq, sha256_hex

COOKIE = "ng_session"
SAFE = {"GET", "HEAD", "OPTIONS"}


@dataclass
class Principal:
    user_id: uuid.UUID
    username: str
    is_admin: bool
    token_hash: str
    csrf: str
    stage: str
    mfa_at: object = None


def client_ip(request: Request) -> str | None:
    # 只信任 Caddy 转发的 X-Forwarded-For【R24】
    peer = request.client.host if request.client else None
    trusted = {p.strip() for p in get_settings().trusted_proxies.split(",")}
    if peer in trusted:
        xff = request.headers.get("x-forwarded-for")
        if xff:
            return xff.split(",")[-1].strip()
    return peer


async def load_session(request: Request) -> Principal | None:
    tok = request.cookies.get(COOKIE)
    if not tok:
        return None
    s = get_settings()
    th = sha256_hex(tok)
    async with db.tx("auth") as conn:
        r = await db.one(conn, """
            UPDATE user_session us SET last_seen_at = now()
              FROM app_user u
             WHERE us.token_hash = :th AND u.id = us.user_id AND NOT u.disabled
               AND us.expires_at > now() AND us.last_seen_at > now() - make_interval(mins => :idle)
            RETURNING us.user_id, u.username, u.is_admin, us.csrf_token, us.stage, us.mfa_at""",
            th=th, idle=s.session_idle_minutes)
    if not r:
        return None
    return Principal(r["user_id"], r["username"], r["is_admin"], th, r["csrf_token"], r["stage"], r["mfa_at"])


def _check_csrf(request: Request, p: Principal) -> None:
    if request.method in SAFE:
        return
    got = request.headers.get("x-csrf-token", "")
    if not got or not consteq(got, p.csrf):
        raise ApiError(403, "csrf", "CSRF 校验失败")


# ---- 简单的进程内限流（全局每用户每分钟 300 次，16.10）----
_hits: dict[str, deque] = defaultdict(deque)


def rate_limit(key: str, limit: int, window: float = 60.0) -> None:
    now = time.monotonic()
    q = _hits[key]
    while q and q[0] < now - window:
        q.popleft()
    if len(q) >= limit:
        raise ApiError(429, "rate_limited", "请求太频繁，请稍后再试")
    q.append(now)


async def session_any(request: Request) -> Principal:
    """过了密码即可（只用于两步验证接口）。"""
    p = await load_session(request)
    if not p:
        raise ApiError(401, "unauthenticated", "请先登录")
    _check_csrf(request, p)
    return p


async def principal(request: Request) -> Principal:
    p = await session_any(request)
    if p.stage != "full":
        raise ApiError(401, "mfa_required", "请先完成两步验证")
    rate_limit(f"u:{p.user_id}", get_settings().global_rate_per_minute)
    return p


async def admin(p: Principal = Depends(principal)) -> Principal:
    if not p.is_admin:
        raise forbidden("只有管理员可以访问")
    return p


async def conn(p: Principal = Depends(principal)) -> AsyncIterator[AsyncConnection]:
    async with db.tx("app", p.user_id) as c:
        yield c


async def auth_conn(p: Principal = Depends(principal)) -> AsyncIterator[AsyncConnection]:
    async with db.tx("auth", p.user_id) as c:
        yield c


async def world_role(c: AsyncConnection, world_id: uuid.UUID) -> str:
    r = await db.scalar(c, "SELECT role FROM world_member WHERE world_id = :w AND user_id = app_uid()", w=world_id)
    if not r:
        raise not_found("世界")
    return r


ORDER = {"viewer": 0, "editor": 1, "owner": 2}


async def require_role(c: AsyncConnection, world_id: uuid.UUID, min_role: str) -> str:
    r = await world_role(c, world_id)
    if ORDER[r] < ORDER[min_role]:
        raise forbidden({"editor": "需要编辑权限", "owner": "只有所有者可以操作"}[min_role])
    return r


# ---- 设备令牌（Worker）----
@dataclass
class Device:
    id: uuid.UUID
    user_id: uuid.UUID
    scopes: list[str]
    config: dict


async def device(authorization: str = Header("")) -> Device:
    if not authorization.lower().startswith("bearer "):
        raise ApiError(401, "unauthenticated", "缺少设备令牌")
    th = sha256_hex(authorization[7:].strip())
    async with db.tx("auth") as c:
        r = await db.one(c, """UPDATE device_token d SET last_seen = now() FROM app_user u
                               WHERE d.token_hash = :th AND d.revoked_at IS NULL AND u.id = d.user_id AND NOT u.disabled
                               RETURNING d.id, d.user_id, d.scopes, d.config""", th=th)
    if not r:
        raise ApiError(401, "unauthenticated", "设备令牌无效或已吊销")
    return Device(r["id"], r["user_id"], list(r["scopes"]), r["config"] or {})


async def device_conn(d: Device = Depends(device)) -> AsyncIterator[AsyncConnection]:
    async with db.tx("app", d.user_id) as c:
        yield c


def need_scope(d: Device, scope: str) -> None:
    if scope not in d.scopes:
        raise forbidden(f"设备令牌缺少权限 {scope}")


async def version_header(if_match: str | None = Header(None)) -> int:
    """写操作必须带 If-Match: <version>（5.2）。"""
    from .crud import if_match as parse
    v = parse(if_match)
    if v is None:
        raise ApiError(428, "if_match_required", "写操作需要 If-Match 版本号")
    return v
