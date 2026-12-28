"""系统管理：系统设置、用户管理、审计日志、备份恢复（16.2、16.6、16.8）。只有管理员。

审计走 admin_audit()：数据库校验调用者是管理员，并自动加 admin. 前缀（H5）。
"""
from __future__ import annotations

import csv
import io
import json
import uuid
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from .. import db
from ..config import get_settings
from ..deps import Principal, admin, client_ip
from ..errors import ApiError, bad_request, not_found
from ..security import hash_password, new_token

router = APIRouter(prefix="/admin", tags=["admin"])

SYSTEM_KEYS = {"site_name", "allow_register", "session_ttl_hours", "login_lock", "object_store", "ai_defaults",
               "backup_schedule", "audit_retention_days", "webhook_url"}


async def _audit(c, action: str, target: str | None, request: Request) -> None:
    await db.execute(c, "SELECT admin_audit(:a, :t, CAST(:ip AS inet))", a=action, t=target, ip=client_ip(request))


@router.get("/settings")
async def get_system(p: Principal = Depends(admin)):
    async with db.tx("auth", p.user_id) as c:
        rs = await db.rows(c, "SELECT key, value FROM system_setting WHERE key <> 'initialized'")
    return {r["key"]: r["value"] for r in rs}


@router.put("/settings")
async def put_system(body: dict[str, Any], request: Request, p: Principal = Depends(admin)):
    bad = set(body) - SYSTEM_KEYS
    if bad:
        raise bad_request("未知的系统设置", keys=sorted(bad))
    # system_setting 对 novel_auth 只读；写入走 novel_cron（维护身份）这条专用连接
    async with db.tx("cron") as c:
        for k, v in body.items():
            await db.execute(c, """INSERT INTO system_setting (key, value, updated_by) VALUES (:k, CAST(:v AS jsonb), :u)
                                   ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_by = EXCLUDED.updated_by, updated_at = now()""",
                             k=k, v=json.dumps(v, ensure_ascii=False), u=p.user_id)  # 标量也要先转成 JSON 文本
    async with db.tx("auth", p.user_id) as c:
        await _audit(c, "settings_change", ",".join(sorted(body)), request)
    return await get_system(p)


@router.get("/users")
async def users(p: Principal = Depends(admin)):
    async with db.tx("auth", p.user_id) as c:
        return await db.rows(c, """SELECT u.id, u.username, u.is_admin, u.disabled, u.created_at, u.totp_secret IS NOT NULL AS totp,
                                          (SELECT max(last_seen_at) FROM user_session s WHERE s.user_id = u.id) AS last_seen
                                     FROM app_user u ORDER BY u.created_at""")


class NewUser(BaseModel):
    username: str = Field(min_length=2, max_length=40, pattern=r"^[A-Za-z0-9_.\-\u4e00-\u9fff]+$")
    password: str | None = Field(None, min_length=10)
    is_admin: bool = False


@router.post("/users")
async def create_user(body: NewUser, request: Request, p: Principal = Depends(admin)):
    pw = body.password or new_token(9)
    uid = uuid.uuid4()
    async with db.tx("auth", p.user_id) as c:
        if await db.scalar(c, "SELECT 1 FROM app_user WHERE username = :u", u=body.username):
            raise ApiError(409, "duplicate", "用户名已存在")
        await db.execute(c, "INSERT INTO app_user (id, username, password_hash, is_admin) VALUES (:id, :u, :h, :a)",
                         id=uid, u=body.username, h=hash_password(pw), a=body.is_admin)
        await _audit(c, "user_create", body.username, request)
    return {"id": str(uid), "username": body.username, "temp_password": None if body.password else pw}


class UserPatch(BaseModel):
    disabled: bool | None = None
    is_admin: bool | None = None


@router.put("/users/{uid}")
async def update_user(uid: uuid.UUID, body: UserPatch, request: Request, p: Principal = Depends(admin)):
    if uid == p.user_id and (body.disabled or body.is_admin is False):
        raise bad_request("不能停用自己或取消自己的管理员")
    async with db.tx("auth", p.user_id) as c:
        sets, params = [], {"id": uid}
        for k in ("disabled", "is_admin"):
            v = getattr(body, k)
            if v is not None:
                sets.append(f"{k} = :{k}")
                params[k] = v
        if sets:
            n = await db.execute(c, f"UPDATE app_user SET {', '.join(sets)} WHERE id = :id", **params)
            if not n:
                raise not_found("用户")
        if body.disabled:
            await db.execute(c, "DELETE FROM user_session WHERE user_id = :id", id=uid)
        await _audit(c, "user_update", str(uid), request)
    return {"ok": True}


@router.post("/users/{uid}/reset-password")
async def reset_password(uid: uuid.UUID, request: Request, p: Principal = Depends(admin)):
    """生成一次性临时密码（16.1 G4）。重置登录密码不影响正文。"""
    pw = new_token(9)
    async with db.tx("auth", p.user_id) as c:
        n = await db.execute(c, "UPDATE app_user SET password_hash = :h WHERE id = :id", h=hash_password(pw), id=uid)
        if not n:
            raise not_found("用户")
        await db.execute(c, "DELETE FROM user_session WHERE user_id = :id", id=uid)
        await _audit(c, "user_reset_password", str(uid), request)
    return {"temp_password": pw}


@router.get("/audit")
async def audit_log(q: str = "", user: str | None = None, action: str | None = None, since: str | None = None,
                    limit: int = 200, fmt: str = "json", p: Principal = Depends(admin)):
    async with db.tx("auth", p.user_id) as c:
        rs = await db.rows(c, """SELECT a.id, a.at, u.username, a.action, a.target, host(a.ip) AS ip, a.source
                                   FROM audit_log a LEFT JOIN app_user u ON u.id = a.actor
                                  WHERE (:q = '' OR a.action ILIKE '%' || :q || '%' OR a.target ILIKE '%' || :q || '%')
                                    AND (CAST(:user AS text) IS NULL OR u.username = :user)
                                    AND (CAST(:action AS text) IS NULL OR a.action = :action)
                                    AND (CAST(:since AS timestamptz) IS NULL OR a.at >= CAST(:since AS timestamptz))
                                  ORDER BY a.at DESC LIMIT :lim""",
                           q=q, user=user, action=action, since=since, lim=min(limit, 5000))
    if fmt == "csv":
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["时间", "用户", "操作", "对象", "IP", "来源"])
        for r in rs:
            w.writerow([r["at"], r["username"], r["action"], r["target"], r["ip"], r["source"]])
        return StreamingResponse(iter([buf.getvalue().encode("utf-8-sig")]), media_type="text/csv",
                                 headers={"Content-Disposition": "attachment; filename=audit.csv"})
    return rs


@router.get("/backups")
async def backups(p: Principal = Depends(admin)):
    # 所有管理员的备份任务都要列出来；job 对鉴权连接只能看到自己建的，这里用维护连接只读查询
    async with db.tx("cron") as c:
        return await db.rows(c, """SELECT id, kind, status, size_bytes, error, created_at, result_key, params FROM job
                                   WHERE kind IN ('backup','restore') ORDER BY created_at DESC LIMIT 30""")


@router.post("/backups")
async def backup_now(request: Request, p: Principal = Depends(admin)):
    jid = uuid.uuid4()
    async with db.tx("auth", p.user_id) as c:
        await db.execute(c, "INSERT INTO job (id, kind, created_by) VALUES (:id, 'backup', :u)", id=jid, u=p.user_id)
        await _audit(c, "backup_request", str(jid), request)
    return {"job_id": str(jid)}


class RestoreIn(BaseModel):
    site_name: str
    target_db: str = Field(pattern=r"^[a-z][a-z0-9_]{2,40}$")


@router.post("/backups/{bid}/restore")
async def restore(bid: uuid.UUID, body: RestoreIn, request: Request, p: Principal = Depends(admin)):
    """恢复到新库（不覆盖当前库）：二次确认要输入站点名。验证后再手动切换 DATABASE_URL。"""
    async with db.tx("auth", p.user_id) as c:
        site = await db.scalar(c, "SELECT value #>> '{}' FROM system_setting WHERE key = 'site_name'") or "NovelGraph"
        if body.site_name != site:
            raise bad_request("站点名不对")
    async with db.tx("cron") as c:
        if not await db.scalar(c, "SELECT 1 FROM job WHERE id = :id AND kind = 'backup' AND status = 'done'", id=bid):
            raise not_found("备份")
    async with db.tx("auth", p.user_id) as c:
        jid = uuid.uuid4()
        await db.execute(c, "INSERT INTO job (id, kind, params, created_by) VALUES (:id, 'restore', CAST(:pa AS jsonb), :u)",
                         id=jid, pa={"backup_id": str(bid), "target_db": body.target_db}, u=p.user_id)
        await _audit(c, "restore_request", f"{bid}->{body.target_db}", request)
    return {"job_id": str(jid)}


@router.get("/info")
async def info(p: Principal = Depends(admin)):
    async with db.tx("auth", p.user_id) as c:
        ver = await db.scalar(c, "SELECT version()")
        n_users = await db.scalar(c, "SELECT count(*) FROM app_user")
    import platform
    async with db.tx("cron") as c:  # 设备与库大小对鉴权连接不可见（RLS），用维护连接只读查询
        db_size = await db.scalar(c, "SELECT pg_database_size(current_database())")
        workers = await db.scalar(c, "SELECT count(*) FROM device_token WHERE revoked_at IS NULL AND last_seen > now() - interval '3 minutes'")
        vec = await db.scalar(c, "SELECT extversion FROM pg_extension WHERE extname = 'vector'")
    obj = 0
    root = Path(get_settings().object_store_dir)
    if root.is_dir():  # shortcut: 目录遍历求和，对象很多时改成定时统计缓存
        obj = sum(f.stat().st_size for f in root.rglob("*") if f.is_file())
    return {"app_version": "1.0.0", "postgres": ver, "python": platform.python_version(), "users": n_users,
            "db_size_bytes": db_size, "object_store_bytes": obj, "workers_online": workers, "pgvector": vec, "db_ok": True,
            "rate_limits": {"global_per_minute": get_settings().global_rate_per_minute, "ask_per_minute": get_settings().ask_rate_per_minute,
                            "export_per_hour": get_settings().export_rate_per_hour}}
