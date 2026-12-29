"""首次初始化、登录、两步验证、会话、私钥密文、设备令牌（16.1、16.10、R24、R36、N24）。

全部走鉴权连接池（novel_auth）。
"""
from __future__ import annotations

import asyncio
import uuid
from datetime import timedelta
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field

from .. import db, sysconf
from ..config import get_settings
from ..deps import COOKIE, Principal, client_ip, principal, session_any
from ..errors import ApiError, bad_request, not_found
from ..security import (b64d, b64e, decrypt_secret, encrypt_secret, hash_password, new_backup_codes, new_token,
                        new_totp_secret, sha256_hex, totp_ok, totp_uri, verify_password)

router = APIRouter(tags=["auth"])


# ---------------- 首次初始化 ----------------
def _setup_token_path() -> Path:
    return Path(get_settings().setup_token_file)


def ensure_setup_token() -> str | None:
    """首次启动时生成一次性初始化令牌，写进 /data/setup-token 和日志【R24】。"""
    p = _setup_token_path()
    if p.exists():
        return p.read_text().strip()
    p.parent.mkdir(parents=True, exist_ok=True)
    tok = new_token(24)
    p.write_text(tok)
    p.chmod(0o600)
    return tok


async def initialized() -> bool:
    async with db.tx("auth") as c:
        return bool(await db.scalar(c, "SELECT value = 'true'::jsonb FROM system_setting WHERE key = 'initialized'"))


@router.get("/setup")
async def setup_status():
    if await initialized():
        raise ApiError(404, "not_found", "已初始化")
    return {"initialized": False}


class SetupIn(BaseModel):
    token: str
    username: str = Field(min_length=2, max_length=40, pattern=r"^[A-Za-z0-9_.\-\u4e00-\u9fff]+$")
    password: str = Field(min_length=10, max_length=200)


@router.post("/setup")
async def setup(body: SetupIn, request: Request, response: Response):
    if await initialized():
        raise ApiError(404, "not_found", "已初始化")
    p = _setup_token_path()
    if not p.exists() or not body.token or p.read_text().strip() != body.token:
        raise ApiError(403, "bad_setup_token", "初始化令牌不对")
    uid = uuid.uuid4()
    async with db.tx("auth") as c:
        await db.execute(c, "SELECT setup_initialize(:id, :u, :h)", id=uid, u=body.username, h=hash_password(body.password))
    p.unlink(missing_ok=True)            # 用后作废
    csrf = await _new_session(uid, "full", request, response)
    async with db.tx("auth", uid) as c:
        await _audit(c, "login", body.username, request)
    return {"user": {"id": str(uid), "username": body.username, "is_admin": True}, "csrf": csrf}


async def _audit(c, action: str, target: str | None, request: Request | None) -> None:
    await db.execute(c, "SELECT audit(:a, :t, CAST(:ip AS inet))", a=action, t=target,
                     ip=client_ip(request) if request else None)


# ---------------- 登录 ----------------
class LoginIn(BaseModel):
    username: str
    password: str
    remember: bool = False


def _int(v: Any, default: int, lo: int, hi: int = 10**6) -> int:
    try:
        n = int(v)
    except (TypeError, ValueError):
        return default
    return n if lo <= n <= hi else default


async def _new_session(uid: uuid.UUID, stage: str, request: Request, response: Response) -> str:
    s = get_settings()
    ttl = _int(await sysconf.get("session_ttl_hours", s.session_ttl_hours), s.session_ttl_hours, 1, 720)   # 系统设置：新会话时长
    tok, csrf = new_token(), new_token(16)
    async with db.tx("auth") as c:
        await db.execute(c, """INSERT INTO user_session (token_hash, user_id, csrf_token, stage, mfa_at, expires_at, ip, user_agent)
                               VALUES (:th, :u, :csrf, :st, CASE WHEN :st = 'full' THEN now() END,
                                       now() + make_interval(hours => :ttl), CAST(:ip AS inet), :ua)""",
                         th=sha256_hex(tok), u=uid, csrf=csrf, st=stage, ttl=ttl,
                         ip=client_ip(request), ua=(request.headers.get("user-agent") or "")[:300])
    response.set_cookie(COOKIE, tok, httponly=True, secure=s.cookie_secure, samesite="strict",
                        max_age=ttl * 3600, path="/")
    return csrf


async def _throttle(ip: str | None, username: str) -> None:
    """同 IP 失败达到 login_lock.attempts 次锁 login_lock.minutes 分钟（系统设置，默认 20 次 / 60 分钟）；
    同账号不锁定，第 3 次起渐进延迟（1、2、4…秒，上限 30 秒）【R24】。"""
    lock = await sysconf.get("login_lock", None)
    lock = lock if isinstance(lock, dict) else {}
    attempts, minutes = _int(lock.get("attempts"), 20, 1), _int(lock.get("minutes"), 60, 1)
    async with db.tx("auth") as c:
        ip_fail = await db.scalar(c, """SELECT count(*) FROM login_attempt
                                        WHERE key = :k AND NOT success AND at > now() - make_interval(mins => :m)""",
                                  k=f"ip:{ip}", m=minutes)
        user_fail = await db.scalar(c, """SELECT count(*) FROM login_attempt
                                          WHERE key = :k AND NOT success AND at > now() - interval '15 minutes'
                                            AND at > coalesce((SELECT max(at) FROM login_attempt WHERE key = :k AND success), '-infinity')""",
                                    k=f"user:{username.lower()}")
    if ip_fail >= attempts:
        raise ApiError(429, "ip_locked", f"失败次数过多，此 IP 已锁定 {minutes} 分钟")
    if user_fail >= 2:
        await asyncio.sleep(min(30, 2 ** (user_fail - 2)))


async def _record(ip: str | None, username: str, ok: bool) -> None:
    async with db.tx("auth") as c:
        await db.execute(c, "INSERT INTO login_attempt (key, success) VALUES (:a, :s), (:b, :s)",
                         a=f"ip:{ip}", b=f"user:{username.lower()}", s=ok)


@router.post("/auth/login")
async def login(body: LoginIn, request: Request, response: Response):
    ip = client_ip(request)
    await _throttle(ip, body.username)
    async with db.tx("auth") as c:
        u = await db.one(c, "SELECT id, username, password_hash, totp_secret, is_admin, disabled FROM app_user WHERE username = :u",
                         u=body.username)
    ok = verify_password(u["password_hash"] if u else None, body.password) and u is not None and not u["disabled"]
    await _record(ip, body.username, ok)
    if not ok:
        async with db.tx("auth") as c:
            await _audit(c, "login.failed", body.username, request)
        raise ApiError(401, "bad_credentials", "用户名或密码不对")
    stage = "password" if u["totp_secret"] else "full"
    csrf = await _new_session(u["id"], stage, request, response)
    async with db.tx("auth", u["id"]) as c:
        await _audit(c, "login", body.username, request)
    return {"stage": stage, "csrf": csrf,
            "user": {"id": str(u["id"]), "username": u["username"], "is_admin": u["is_admin"]}}


class TotpIn(BaseModel):
    code: str


@router.post("/auth/totp/verify")
async def totp_verify(body: TotpIn, request: Request, response: Response, p: Principal = Depends(session_any)):
    """两步验证。通过后更换会话令牌【R36】。"""
    async with db.tx("auth", p.user_id) as c:
        u = await db.one(c, "SELECT totp_secret, totp_key_id FROM app_user WHERE id = :u", u=p.user_id)
        good = False
        if u and u["totp_secret"]:
            secret = decrypt_secret(u["totp_secret"], u["totp_key_id"]).decode()
            good = totp_ok(secret, body.code)
            if not good:      # 一次性备用码
                n = await db.execute(c, """UPDATE totp_backup_code SET used_at = now()
                                           WHERE user_id = :u AND code_hash = :h AND used_at IS NULL""",
                                     u=p.user_id, h=sha256_hex(body.code.strip().lower()))
                good = n == 1
        if not good:
            await _audit(c, "login.mfa_failed", p.username, request)
            raise ApiError(401, "bad_code", "验证码不对")
        await db.execute(c, "DELETE FROM user_session WHERE token_hash = :th", th=p.token_hash)
    csrf = await _new_session(p.user_id, "full", request, response)
    return {"stage": "full", "csrf": csrf}


@router.post("/auth/logout")
async def logout(request: Request, response: Response, p: Principal = Depends(session_any)):
    async with db.tx("auth", p.user_id) as c:
        await db.execute(c, "DELETE FROM user_session WHERE token_hash = :th", th=p.token_hash)
        await _audit(c, "logout", p.username, request)
    response.delete_cookie(COOKIE, path="/")
    return {"ok": True}


@router.get("/auth/session")
async def session_info(request: Request):
    """前端启动时调用：是否初始化、是否登录、CSRF 令牌、有没有密钥对。"""
    from ..deps import load_session
    if not await initialized():
        return {"initialized": False}
    p = await load_session(request)
    if not p:
        return {"initialized": True, "authenticated": False}
    out: dict[str, Any] = {"initialized": True, "authenticated": True, "stage": p.stage, "csrf": p.csrf,
                           "user": {"id": str(p.user_id), "username": p.username, "is_admin": p.is_admin}}
    if p.stage == "full":
        async with db.tx("auth", p.user_id) as c:
            out["has_keypair"] = bool(await db.scalar(c, "SELECT count(*) FROM user_keypair WHERE user_id = :u", u=p.user_id))
            out["totp_enabled"] = bool(await db.scalar(c, "SELECT totp_secret IS NOT NULL FROM app_user WHERE id = :u", u=p.user_id))
    return out


# ---------------- 改密码、两步验证 ----------------
class PasswordIn(BaseModel):
    old_password: str
    new_password: str = Field(min_length=10, max_length=200)


@router.put("/me/password")
async def change_password(body: PasswordIn, request: Request, p: Principal = Depends(principal)):
    async with db.tx("auth", p.user_id) as c:
        h = await db.scalar(c, "SELECT password_hash FROM app_user WHERE id = :u", u=p.user_id)
        if not verify_password(h, body.old_password):
            raise ApiError(401, "bad_credentials", "原密码不对")
        await db.execute(c, "UPDATE app_user SET password_hash = :h WHERE id = :u", h=hash_password(body.new_password), u=p.user_id)
        await db.execute(c, "DELETE FROM user_session WHERE user_id = :u AND token_hash <> :th", u=p.user_id, th=p.token_hash)
        await _audit(c, "password.change", p.username, request)
    return {"ok": True}


async def _reauth(c, uid: uuid.UUID, password: str | None, code: str | None) -> None:
    """改动私钥密文、关闭两步验证前再验证一次【N24】。"""
    u = await db.one(c, "SELECT password_hash, totp_secret, totp_key_id FROM app_user WHERE id = :u", u=uid)
    if password and verify_password(u["password_hash"], password):
        return
    if code and u["totp_secret"] and totp_ok(decrypt_secret(u["totp_secret"], u["totp_key_id"]).decode(), code):
        return
    raise ApiError(401, "reauth_required", "请再输入一次登录密码或两步验证码")


@router.post("/auth/totp/setup")
async def totp_setup(p: Principal = Depends(principal)):
    """生成新密钥，返回 otpauth 链接；用户扫码后用 /auth/totp/enable 确认。密钥暂存在会话里不落库。"""
    secret = new_totp_secret()
    _pending_totp[p.token_hash] = secret
    return {"secret": secret, "uri": totp_uri(secret, p.username)}


_pending_totp: dict[str, str] = {}


@router.post("/auth/totp/enable")
async def totp_enable(body: TotpIn, request: Request, p: Principal = Depends(principal)):
    secret = _pending_totp.get(p.token_hash)
    if not secret or not totp_ok(secret, body.code):
        raise ApiError(401, "bad_code", "验证码不对")
    blob, kid = encrypt_secret(secret.encode())
    codes = new_backup_codes()
    async with db.tx("auth", p.user_id) as c:
        await db.execute(c, "UPDATE app_user SET totp_secret = :s, totp_key_id = :k WHERE id = :u", s=blob, k=kid, u=p.user_id)
        await db.execute(c, "DELETE FROM totp_backup_code WHERE user_id = :u", u=p.user_id)
        for code in codes:
            await db.execute(c, "INSERT INTO totp_backup_code (user_id, code_hash) VALUES (:u, :h)", u=p.user_id, h=sha256_hex(code))
        await _audit(c, "totp.enable", p.username, request)
    _pending_totp.pop(p.token_hash, None)
    return {"backup_codes": codes}


class ReauthIn(BaseModel):
    password: str | None = None
    code: str | None = None


@router.post("/auth/totp/disable")
async def totp_disable(body: ReauthIn, request: Request, p: Principal = Depends(principal)):
    async with db.tx("auth", p.user_id) as c:
        await _reauth(c, p.user_id, body.password, body.code)
        await db.execute(c, "UPDATE app_user SET totp_secret = NULL, totp_key_id = NULL WHERE id = :u", u=p.user_id)
        await db.execute(c, "DELETE FROM totp_backup_code WHERE user_id = :u", u=p.user_id)
        await _audit(c, "totp.disable", p.username, request)
    return {"ok": True}


@router.post("/auth/backup-codes")
async def backup_codes(body: ReauthIn, request: Request, p: Principal = Depends(principal)):
    codes = new_backup_codes()
    async with db.tx("auth", p.user_id) as c:
        await _reauth(c, p.user_id, body.password, body.code)
        await db.execute(c, "DELETE FROM totp_backup_code WHERE user_id = :u", u=p.user_id)
        for code in codes:
            await db.execute(c, "INSERT INTO totp_backup_code (user_id, code_hash) VALUES (:u, :h)", u=p.user_id, h=sha256_hex(code))
        await _audit(c, "totp.backup_codes", p.username, request)
    return {"backup_codes": codes}


# ---------------- 会话管理 ----------------
@router.get("/me/sessions")
async def my_sessions(p: Principal = Depends(principal)):
    async with db.tx("auth", p.user_id) as c:
        rs = await db.rows(c, """SELECT left(token_hash, 16) AS id, stage, host(ip) AS ip, user_agent, created_at, last_seen_at,
                                        token_hash = :th AS current
                                   FROM user_session WHERE user_id = :u AND expires_at > now() ORDER BY last_seen_at DESC""",
                           u=p.user_id, th=p.token_hash)
    return rs


@router.delete("/me/sessions/{sid}")
async def kill_session(sid: str, p: Principal = Depends(principal)):
    async with db.tx("auth", p.user_id) as c:
        n = await db.execute(c, "DELETE FROM user_session WHERE user_id = :u AND left(token_hash, 16) = :s AND token_hash <> :th",
                             u=p.user_id, s=sid, th=p.token_hash)
    if not n:
        raise not_found("会话")
    return {"ok": True}


# ---------------- 密钥对（私钥密文只经鉴权连接）----------------
class KeypairIn(BaseModel):
    ecdh_pub: str
    sign_pub: str
    private_cipher: str
    private_nonce: str
    kdf_salt: str
    kdf_params: dict
    recovery_cipher: str
    recovery_nonce: str
    recovery_salt: str
    recovery_kdf: dict


def _kp_out(r: dict) -> dict:
    return {k: (b64e(v) if isinstance(v, (bytes, memoryview)) else v) for k, v in r.items()}


@router.get("/me/keypair")
async def get_keypair(p: Principal = Depends(principal)):
    async with db.tx("auth", p.user_id) as c:
        r = await db.one(c, """SELECT k.key_no, k.private_cipher, k.private_nonce, k.kdf_salt, k.kdf_params,
                                      pk.ecdh_pub, pk.sign_pub, pk.fingerprint
                                 FROM user_keypair k JOIN user_public_key pk USING (user_id, key_no)
                                WHERE k.user_id = :u ORDER BY k.key_no DESC LIMIT 1""", u=p.user_id)
    if not r:
        raise not_found("密钥对")
    return _kp_out({k: bytes(v) if isinstance(v, memoryview) else v for k, v in r.items()})


@router.post("/me/keypair")
async def create_keypair(body: KeypairIn, request: Request, p: Principal = Depends(principal)):
    """首次设置加密口令：上传公钥与两份私钥密文。换密钥对（怀疑泄露）也走这里，key_no + 1【R22】。"""
    async with db.tx("auth", p.user_id) as c:
        if await db.scalar(c, "SELECT 1 FROM user_keypair WHERE user_id = :u", u=p.user_id):
            raise ApiError(409, "exists", "已有密钥对；更换密钥对请用 /me/keypair/rotate")
        # 以前关闭过加密口令：公钥只增不改，新密钥对用下一个编号
        no = await db.scalar(c, "SELECT coalesce(max(key_no), 0) + 1 FROM user_public_key WHERE user_id = :u", u=p.user_id)
        fp = await _insert_keypair(c, p.user_id, no, body)
        await _audit(c, "keypair.create", str(no), request)
    return {"key_no": no, "fingerprint": fp}


async def _insert_keypair(c, uid, no: int, body: KeypairIn) -> str:
    fp = await db.scalar(c, """INSERT INTO user_public_key (user_id, key_no, ecdh_pub, sign_pub, fingerprint)
                               VALUES (:u, :n, :e, :s, '') RETURNING fingerprint""",
                         u=uid, n=no, e=b64d(body.ecdh_pub), s=b64d(body.sign_pub))
    await db.execute(c, """INSERT INTO user_keypair (user_id, key_no, private_cipher, private_nonce, kdf_salt, kdf_params,
                                                     recovery_cipher, recovery_nonce, recovery_salt, recovery_kdf)
                           VALUES (:u, :n, :pc, :pn, :ks, CAST(:kp AS jsonb), :rc, :rn, :rs, CAST(:rk AS jsonb))""",
                     u=uid, n=no, pc=b64d(body.private_cipher), pn=b64d(body.private_nonce), ks=b64d(body.kdf_salt),
                     kp=body.kdf_params, rc=b64d(body.recovery_cipher), rn=b64d(body.recovery_nonce),
                     rs=b64d(body.recovery_salt), rk=body.recovery_kdf)
    return fp


class RotateKeypairIn(KeypairIn):
    password: str | None = None
    code: str | None = None


@router.post("/me/keypair/rotate")
async def rotate_keypair(body: RotateKeypairIn, request: Request, p: Principal = Depends(principal)):
    async with db.tx("auth", p.user_id) as c:
        await _reauth(c, p.user_id, body.password, body.code)
        no = await db.scalar(c, "SELECT coalesce(max(key_no), 0) + 1 FROM user_public_key WHERE user_id = :u", u=p.user_id)
        fp = await _insert_keypair(c, p.user_id, no, body)
        await db.execute(c, "DELETE FROM user_keypair WHERE user_id = :u AND key_no < :n", u=p.user_id, n=no)
        await _audit(c, "keypair.rotate", str(no), request)
    return {"key_no": no, "fingerprint": fp}


class RewrapIn(BaseModel):
    private_cipher: str
    private_nonce: str
    kdf_salt: str
    kdf_params: dict
    password: str | None = None
    code: str | None = None


@router.put("/me/keypair")
async def rewrap_keypair(body: RewrapIn, request: Request, p: Principal = Depends(principal)):
    """修改加密口令：只重新包裹私钥，正文不用重新加密。"""
    async with db.tx("auth", p.user_id) as c:
        await _reauth(c, p.user_id, body.password, body.code)
        n = await db.execute(c, """UPDATE user_keypair SET private_cipher = :pc, private_nonce = :pn, kdf_salt = :ks, kdf_params = CAST(:kp AS jsonb)
                                   WHERE user_id = :u AND key_no = (SELECT max(key_no) FROM user_keypair WHERE user_id = :u)""",
                             pc=b64d(body.private_cipher), pn=b64d(body.private_nonce), ks=b64d(body.kdf_salt),
                             kp=body.kdf_params, u=p.user_id)
        if not n:
            raise not_found("密钥对")
        await _audit(c, "passphrase.change", None, request)
    return {"ok": True}


@router.get("/me/recovery")
async def get_recovery(p: Principal = Depends(principal)):
    """取恢复码加密的那份私钥（恢复码在浏览器里派生密钥解开）。"""
    async with db.tx("auth", p.user_id) as c:
        r = await db.one(c, """SELECT key_no, recovery_cipher, recovery_nonce, recovery_salt, recovery_kdf FROM user_keypair
                               WHERE user_id = :u ORDER BY key_no DESC LIMIT 1""", u=p.user_id)
    if not r:
        raise not_found("密钥对")
    return _kp_out({k: bytes(v) if isinstance(v, memoryview) else v for k, v in r.items()})


class RecoveryIn(BaseModel):
    private_cipher: str
    private_nonce: str
    kdf_salt: str
    kdf_params: dict
    recovery_cipher: str
    recovery_nonce: str
    recovery_salt: str
    recovery_kdf: dict
    password: str | None = None
    code: str | None = None


@router.post("/me/recovery")
async def use_recovery(body: RecoveryIn, request: Request, p: Principal = Depends(principal)):
    """用恢复码重设加密口令：上传新口令包裹的私钥和新恢复码包裹的私钥，旧恢复码作废。"""
    async with db.tx("auth", p.user_id) as c:
        await _reauth(c, p.user_id, body.password, body.code)
        n = await db.execute(c, """UPDATE user_keypair SET private_cipher = :pc, private_nonce = :pn, kdf_salt = :ks, kdf_params = CAST(:kp AS jsonb),
                                          recovery_cipher = :rc, recovery_nonce = :rn, recovery_salt = :rs, recovery_kdf = CAST(:rk AS jsonb)
                                   WHERE user_id = :u AND key_no = (SELECT max(key_no) FROM user_keypair WHERE user_id = :u)""",
                             pc=b64d(body.private_cipher), pn=b64d(body.private_nonce), ks=b64d(body.kdf_salt), kp=body.kdf_params,
                             rc=b64d(body.recovery_cipher), rn=b64d(body.recovery_nonce), rs=b64d(body.recovery_salt),
                             rk=body.recovery_kdf, u=p.user_id)
        if not n:
            raise not_found("密钥对")
        await _audit(c, "passphrase.recovery_reset", None, request)
    return {"ok": True}


# ---------------- 设备令牌（Worker）----------------
class DeviceIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    scopes: list[str] = ["tasks", "chapters:read", "suggestions:write"]
    config: dict = {}


ALLOWED_SCOPES = {"tasks", "chapters:read", "suggestions:write"}


@router.get("/me/devices")
async def list_devices(p: Principal = Depends(principal)):
    async with db.tx("auth", p.user_id) as c:
        return await db.rows(c, """SELECT id, name, scopes, config, last_seen, revoked_at, created_at FROM device_token
                                   WHERE user_id = :u ORDER BY created_at DESC""", u=p.user_id)


@router.post("/me/devices")
async def create_device(body: DeviceIn, request: Request, p: Principal = Depends(principal)):
    if not set(body.scopes) <= ALLOWED_SCOPES:
        raise bad_request("未知的权限范围")
    tok = "ngd_" + new_token(32)
    did = uuid.uuid4()
    async with db.tx("auth", p.user_id) as c:
        await db.execute(c, """INSERT INTO device_token (id, user_id, name, token_hash, scopes, config)
                               VALUES (:id, :u, :n, :th, ARRAY(SELECT jsonb_array_elements_text(CAST(:sc AS jsonb))), CAST(:cf AS jsonb))""",
                         id=did, u=p.user_id, n=body.name, th=sha256_hex(tok), sc=body.scopes, cf=body.config)
        await _audit(c, "device.create", body.name, request)
    return {"id": str(did), "token": tok}       # 明文只显示一次


class DeviceCfgIn(BaseModel):
    config: dict


@router.put("/me/devices/{did}")
async def update_device(did: uuid.UUID, body: DeviceCfgIn, p: Principal = Depends(principal)):
    async with db.tx("auth", p.user_id) as c:
        n = await db.execute(c, "UPDATE device_token SET config = CAST(:cf AS jsonb) WHERE id = :id AND user_id = :u",
                             cf=body.config, id=did, u=p.user_id)
    if not n:
        raise not_found("设备")
    return {"ok": True}


@router.delete("/me/devices/{did}")
async def revoke_device(did: uuid.UUID, request: Request, p: Principal = Depends(principal)):
    async with db.tx("auth", p.user_id) as c:
        n = await db.execute(c, "UPDATE device_token SET revoked_at = now() WHERE id = :id AND user_id = :u AND revoked_at IS NULL",
                             id=did, u=p.user_id)
        if not n:
            raise not_found("设备")
        await db.execute(c, "SELECT pg_notify('device_revoked', :id)", id=str(did))   # 网关立即断开【18.1】
        await _audit(c, "device.revoke", str(did), request)
    return {"ok": True}


# ---------------- 注销账号 ----------------
@router.post("/me/delete")
async def delete_account(body: ReauthIn, request: Request, p: Principal = Depends(principal)):
    """注销前必须转移或删除自己是唯一 owner 的世界（16.11）。实际匿名化由定时任务执行。"""
    async with db.tx("app", p.user_id) as c:
        sole = await db.rows(c, """SELECT w.id, w.name FROM world w JOIN world_member m ON m.world_id = w.id
                                   WHERE m.user_id = app_uid() AND m.role = 'owner'
                                     AND NOT EXISTS (SELECT 1 FROM world_member o WHERE o.world_id = w.id AND o.role = 'owner' AND o.user_id <> m.user_id)""")
    if sole:
        raise ApiError(409, "sole_owner", "先转移或删除你是唯一所有者的世界", {"worlds": sole})
    async with db.tx("auth", p.user_id) as c:
        await _reauth(c, p.user_id, body.password, body.code)
        if await db.scalar(c, "SELECT 1 FROM job WHERE kind = 'delete_account' AND status = 'queued' AND created_by = :u", u=p.user_id):
            raise ApiError(409, "already_pending", "已经提交过注销申请，可以先取消再重新申请")
        jid = uuid.uuid4()
        await db.execute(c, """INSERT INTO job (id, kind, params, created_by) VALUES (:id, 'delete_account', CAST(:pa AS jsonb), :u)""",
                         id=jid, pa={"user_id": str(p.user_id)}, u=p.user_id)
        await _audit(c, "account.delete_request", p.username, request)
    return {"job_id": str(jid)}


@router.get("/me/delete")
async def delete_status(p: Principal = Depends(principal)):
    """有没有待执行的注销申请；executes_at = 申请时间 + 24 小时（等待期内可取消）。"""
    async with db.tx("app", p.user_id) as c:
        j = await db.one(c, """SELECT id, created_at, created_at + interval '24 hours' AS executes_at FROM job
                               WHERE kind = 'delete_account' AND status = 'queued' AND created_by = app_uid()""")
    return {"pending": {"job_id": str(j["id"]), "created_at": j["created_at"], "executes_at": j["executes_at"]} if j else None}


@router.delete("/me/delete")
async def cancel_delete(request: Request, p: Principal = Depends(principal)):
    """等待期内取消注销。"""
    async with db.tx("app", p.user_id) as c:
        n = await db.execute(c, "UPDATE job SET status = 'cancelled' WHERE kind = 'delete_account' AND status = 'queued' AND created_by = app_uid()")
    if not n:
        raise not_found("注销申请")
    async with db.tx("auth", p.user_id) as c:
        await _audit(c, "account.delete_cancel", p.username, request)
    return {"ok": True}


# ---------------- 凭邀请注册（16.3）----------------
class RegisterIn(BaseModel):
    invite_token: str = ""
    username: str = Field(min_length=2, max_length=40, pattern=r"^[A-Za-z0-9_.\-\u4e00-\u9fff]+$")
    password: str = Field(min_length=10, max_length=200)


@router.post("/auth/register")
async def register(body: RegisterIn, request: Request, response: Response):
    """只有带有效邀请才能注册（系统设置 allow_register 打开时可以不带邀请）。
    带邀请时在同一流程里接受邀请（消耗令牌，G5），返回 world_id；邀请在注册过程中被别人抢先用掉则撤销新账号并返回 410。"""
    from ..deps import rate_limit
    rate_limit(f"reg:{client_ip(request)}", 10, 3600)
    th = sha256_hex(body.invite_token) if body.invite_token else None
    open_reg = sysconf_true(await sysconf.get("allow_register", False))
    async with db.tx("auth") as c:
        valid = bool(th and await db.scalar(c, "SELECT invitation_valid(:th)", th=th))
        if not open_reg and not valid:
            raise ApiError(410, "invite_invalid", "邀请无效、已使用、已撤销或已过期")
        if await db.scalar(c, "SELECT 1 FROM app_user WHERE lower(username) = lower(:u)", u=body.username):
            raise ApiError(409, "duplicate", "用户名已存在")
        uid = uuid.uuid4()
        await db.execute(c, "INSERT INTO app_user (id, username, password_hash) VALUES (:id, :u, :h)",
                         id=uid, u=body.username, h=hash_password(body.password))
    world_id = None
    if valid:
        try:
            async with db.tx("app", uid) as c:
                world_id = await db.scalar(c, "SELECT accept_invitation(:th)", th=th)
                for o in await db.rows(c, "SELECT user_id FROM world_member WHERE world_id = :w AND role = 'owner'", w=world_id):
                    await db.execute(c, "SELECT notify(:u, :w, 'member_waiting_key', :t, :l)", u=o["user_id"], w=world_id,
                                     t=f"{body.username} 加入了世界，等待授权正文", l=f"/w/{world_id}/settings/members")
        except Exception:
            if not open_reg:        # 令牌被抢先用掉：不留下没有任何世界权限的账号
                async with db.tx("auth") as c:
                    await db.execute(c, "DELETE FROM app_user WHERE id = :id", id=uid)
                raise ApiError(410, "invite_invalid", "邀请无效、已使用、已撤销或已过期")
            world_id = None
    csrf = await _new_session(uid, "full", request, response)
    async with db.tx("auth", uid) as c:
        await _audit(c, "account.register", body.username, request)
    return {"user": {"id": str(uid), "username": body.username, "is_admin": False}, "csrf": csrf,
            "world_id": str(world_id) if world_id else None}


def sysconf_true(v: Any) -> bool:
    return v is True



# ---------------- 关闭加密口令 ----------------
@router.post("/me/keypair/disable")
async def disable_keypair(body: ReauthIn, request: Request, p: Principal = Depends(principal)):
    """删除私钥密文，以后登录不用再解锁。前提：你在任何加密世界里都没有正文密钥（否则会永远读不了那些正文）。
    公钥保留（只增不改，用于验旧签名）。以后可以重新设置加密口令（新的密钥对）。"""
    async with db.tx("app", p.user_id) as c:
        worlds = await db.rows(c, """SELECT DISTINCT w.id, w.name FROM world_key k JOIN world w ON w.id = k.world_id
                                     WHERE k.user_id = app_uid() AND w.encrypt_body AND w.deleted_at IS NULL""")
    if worlds:
        raise ApiError(409, "encrypted_worlds", "你还持有这些加密世界的正文密钥：先关闭它们的正文加密，或退出这些世界", {"worlds": worlds})
    async with db.tx("auth", p.user_id) as c:
        await _reauth(c, p.user_id, body.password, body.code)
        await db.execute(c, "DELETE FROM user_keypair WHERE user_id = :u", u=p.user_id)
        await _audit(c, "passphrase.disable", p.username, request)
    async with db.tx("app", p.user_id) as c:
        await db.execute(c, """INSERT INTO user_setting (user_id, prefs) VALUES (app_uid(), '{"no_encryption": true}')
                               ON CONFLICT (user_id) DO UPDATE SET prefs = user_setting.prefs || '{"no_encryption": true}', updated_at = now()""")
    return {"ok": True}
