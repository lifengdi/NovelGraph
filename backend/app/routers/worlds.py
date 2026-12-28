"""世界、成员、邀请、世界设置、世界密钥与轮换、清除世界（16.2、16.3、6.2、J3）。"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncConnection

from .. import crud, db
from ..deps import Principal, client_ip, conn, principal, require_role, version_header, world_role
from ..errors import ApiError, bad_request, not_found
from ..security import b64d, b64e, new_token, sha256_hex
from ..services.seed import seed_world_defaults

router = APIRouter(tags=["worlds"])

WORLD = crud.Resource("world", ["name", "description", "genre", "calendar", "settings", "encrypt_body"], label="世界",
                      read_cols=["id", "name", "description", "genre", "calendar", "settings", "encrypt_body", "key_version",
                                 "rotation", "rotation_required", "dict_rev", "version", "created_at", "updated_at", "archived_at"])


async def audit(c: AsyncConnection, action: str, target: str | None = None, request: Request | None = None) -> None:
    await db.execute(c, "SELECT audit(:a, :t, CAST(:ip AS inet))", a=action, t=target, ip=client_ip(request) if request else None)


# ---------------- 世界 ----------------
@router.get("/worlds")
async def list_worlds(c: AsyncConnection = Depends(conn)):
    rs = await db.rows(c, f"""SELECT {', '.join('w.' + x for x in WORLD.read_cols)}, m.role,
                                     (SELECT count(*) FROM book b WHERE b.world_id = w.id AND b.deleted_at IS NULL) AS n_books,
                                     (SELECT count(*) FROM entity e WHERE e.world_id = w.id AND e.deleted_at IS NULL) AS n_entities
                                FROM world w JOIN world_member m ON m.world_id = w.id AND m.user_id = app_uid()
                               WHERE w.deleted_at IS NULL ORDER BY w.created_at""")
    return rs


class WorldIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    description: str | None = None
    genre: str | None = None
    encrypt_body: bool = True
    calendar: dict = {}
    preset: Literal["xianxia", "blank"] = "xianxia"


@router.post("/worlds")
async def create_world(body: WorldIn, request: Request, c: AsyncConnection = Depends(conn)):
    wid = uuid.uuid4()
    await db.execute(c, "SELECT create_world(:id, :n)", id=wid, n=body.name)
    await db.execute(c, """UPDATE world SET description = :d, genre = :g, encrypt_body = :e, calendar = CAST(:cal AS jsonb)
                           WHERE id = :id""", d=body.description, g=body.genre, e=body.encrypt_body, cal=body.calendar, id=wid)
    await seed_world_defaults(c, wid, body.preset)
    await audit(c, "world.create", str(wid), request)
    return await get_world(wid, c)


@router.get("/worlds/{w}")
async def get_world(w: uuid.UUID, c: AsyncConnection = Depends(conn)):
    row = crud.norm(await db.one(c, f"SELECT {WORLD.select()} FROM world WHERE id = :w AND deleted_at IS NULL", w=w))
    if not row:
        raise not_found("世界")
    row["role"] = await world_role(c, w)
    return row


class WorldPatch(BaseModel):
    name: str | None = None
    description: str | None = None
    genre: str | None = None
    calendar: dict | None = None
    encrypt_body: bool | None = None


@router.put("/worlds/{w}")
async def update_world(w: uuid.UUID, body: WorldPatch, version: int = Depends(version_header),
                       c: AsyncConnection = Depends(conn)):
    await require_role(c, w, "owner")
    data = body.model_dump(exclude_none=True)
    if not data:
        return await get_world(w, c)
    sets = ", ".join(f"{k} = {crud._cast(WORLD, k)}" for k in data)
    params = {k: (crud.json.dumps(v) if isinstance(v, dict) else v) for k, v in data.items()}
    row = await db.one(c, f"UPDATE world SET {sets} WHERE id = :_w AND version = :_v AND deleted_at IS NULL RETURNING {WORLD.select()}",
                       _w=w, _v=version, **params)
    if not row:
        cur = await db.one(c, f"SELECT {WORLD.select()} FROM world WHERE id = :w", w=w)
        raise crud.conflict(crud.norm(cur))
    return crud.norm(row)


@router.post("/worlds/{w}/archive")
async def archive_world(w: uuid.UUID, archived: bool = True, c: AsyncConnection = Depends(conn)):
    await require_role(c, w, "owner")
    await db.execute(c, "UPDATE world SET archived_at = CASE WHEN :a THEN now() END WHERE id = :w", a=archived, w=w)
    return {"ok": True}


# ---------------- 世界设置（world.settings：sync、ai、display、encrypt_outline…）----------------
@router.get("/worlds/{w}/settings")
async def get_settings_(w: uuid.UUID, c: AsyncConnection = Depends(conn)):
    await world_role(c, w)
    return await db.scalar(c, "SELECT settings FROM world WHERE id = :w", w=w) or {}


@router.put("/worlds/{w}/settings")
async def put_settings(w: uuid.UUID, body: dict[str, Any], request: Request, c: AsyncConnection = Depends(conn)):
    """按顶层键合并。提示词模板只有 owner 能改，并写审计（18.7）。"""
    role = await world_role(c, w)
    if role != "owner":
        raise ApiError(403, "forbidden", "只有所有者可以修改世界设置")
    allowed = {"sync", "ai", "display", "encrypt_outline", "guide", "relation_types", "realm_order", "tags"}
    bad = set(body) - allowed
    if bad:
        raise bad_request("未知的设置项", keys=sorted(bad))
    if "sync" in body:
        mode = (body["sync"] or {}).get("mode", "review")
        if mode not in ("auto", "review", "off"):
            raise bad_request("同步模式只能是 auto / review / off")
    cur = await db.scalar(c, "SELECT settings FROM world WHERE id = :w FOR UPDATE", w=w) or {}
    if "ai" in body and (body["ai"] or {}).get("prompts") != (cur.get("ai") or {}).get("prompts"):
        await audit(c, "world.prompts_change", str(w), request)
    cur.update(body)
    await db.execute(c, "UPDATE world SET settings = CAST(:s AS jsonb) WHERE id = :w", s=cur, w=w)
    return cur


# ---------------- 成员 ----------------
@router.get("/worlds/{w}/members")
async def members(w: uuid.UUID, c: AsyncConnection = Depends(conn)):
    await world_role(c, w)
    return await db.rows(c, """
        SELECT m.user_id, u.username, m.role,
               pk.key_no, pk.fingerprint, encode(pk.ecdh_pub, 'base64') AS ecdh_pub, encode(pk.sign_pub, 'base64') AS sign_pub,
               EXISTS (SELECT 1 FROM world_key k JOIN world w ON w.id = k.world_id
                        WHERE k.world_id = m.world_id AND k.user_id = m.user_id AND k.key_version = w.key_version) AS has_key
          FROM world_member m JOIN app_user u ON u.id = m.user_id
          LEFT JOIN LATERAL (SELECT * FROM user_public_key p WHERE p.user_id = m.user_id ORDER BY key_no DESC LIMIT 1) pk ON true
         WHERE m.world_id = :w ORDER BY m.role, u.username""", w=w)


class RoleIn(BaseModel):
    role: Literal["owner", "editor", "viewer"]


@router.put("/worlds/{w}/members/{uid}")
async def set_role(w: uuid.UUID, uid: uuid.UUID, body: RoleIn, request: Request, c: AsyncConnection = Depends(conn)):
    await require_role(c, w, "owner")
    n = await db.execute(c, "UPDATE world_member SET role = :r WHERE world_id = :w AND user_id = :u", r=body.role, w=w, u=uid)
    if not n:
        raise not_found("成员")
    await audit(c, "world.member_role", f"{w}:{uid}:{body.role}", request)
    return {"ok": True}


@router.delete("/worlds/{w}/members/{uid}")
async def remove_member(w: uuid.UUID, uid: uuid.UUID, c: AsyncConnection = Depends(conn)):
    """移除成员：删 world_key、删成员、标记待轮换（J5）；前端随后引导所有者发起密钥轮换。"""
    await db.execute(c, "SELECT remove_member(:w, :u)", w=w, u=uid)
    return {"ok": True, "rotation_required": True}


# ---------------- 邀请 ----------------
class InviteIn(BaseModel):
    role: Literal["editor", "viewer"] = "editor"
    days: int = Field(7, ge=1, le=30)


@router.get("/worlds/{w}/invitations")
async def list_invites(w: uuid.UUID, c: AsyncConnection = Depends(conn)):
    await require_role(c, w, "owner")
    return await db.rows(c, """SELECT i.id, i.role, i.expires_at, i.used_at, i.revoked_at, u.username AS used_by_name, i.created_by
                                 FROM invitation i LEFT JOIN app_user u ON u.id = i.used_by
                                WHERE i.world_id = :w ORDER BY i.expires_at DESC""", w=w)


@router.post("/worlds/{w}/invitations")
async def create_invite(w: uuid.UUID, body: InviteIn, request: Request, c: AsyncConnection = Depends(conn),
                        p: Principal = Depends(principal)):
    await require_role(c, w, "owner")
    tok = new_token(24)
    iid = uuid.uuid4()
    await db.execute(c, """INSERT INTO invitation (id, world_id, role, token_hash, created_by, expires_at)
                           VALUES (:id, :w, :r, :th, :u, now() + make_interval(days => :d))""",
                     id=iid, w=w, r=body.role, th=sha256_hex(tok), u=p.user_id, d=body.days)
    await audit(c, "invite.create", f"{w}:{body.role}", request)
    return {"id": str(iid), "token": tok, "path": f"/invite/{tok}"}


@router.delete("/worlds/{w}/invitations/{iid}")
async def revoke_invite(w: uuid.UUID, iid: uuid.UUID, c: AsyncConnection = Depends(conn)):
    await require_role(c, w, "owner")
    n = await db.execute(c, "UPDATE invitation SET revoked_at = now() WHERE id = :id AND world_id = :w AND revoked_at IS NULL", id=iid, w=w)
    if not n:
        raise not_found("邀请")
    return {"ok": True}


@router.post("/invite/{token}/accept")
async def accept_invite(token: str, request: Request, c: AsyncConnection = Depends(conn), p: Principal = Depends(principal)):
    try:
        wid = await db.scalar(c, "SELECT accept_invitation(:th)", th=sha256_hex(token))
    except Exception as e:  # 28000：无效、已用、过期
        if "28000" in str(getattr(getattr(e, "orig", None), "sqlstate", "")) or "invitation invalid" in str(e):
            raise ApiError(410, "invite_invalid", "邀请无效、已使用、已撤销或已过期")
        raise
    owners = await db.rows(c, "SELECT user_id FROM world_member WHERE world_id = :w AND role = 'owner'", w=wid)
    for o in owners:
        await db.execute(c, "SELECT notify(:u, :w, 'member_waiting_key', :t, :l)", u=o["user_id"], w=wid,
                         t=f"{p.username} 加入了世界，等待授权正文", l=f"/w/{wid}/settings/members")
    return {"world_id": str(wid)}


# ---------------- 世界密钥（包裹后的 DEK）----------------
def _wk(r: dict) -> dict:
    return {k: (b64e(bytes(v)) if isinstance(v, (bytes, memoryview)) else v) for k, v in r.items()}


@router.get("/worlds/{w}/keys/me")
async def my_world_keys(w: uuid.UUID, c: AsyncConnection = Depends(conn)):
    """本人的全部版本（轮换期间需要旧版本和新版本）。附包裹者的签名公钥，供浏览器验签【R22】。"""
    await world_role(c, w)
    rs = await db.rows(c, """SELECT k.key_version, k.recipient_key_no, k.ephemeral_pub, k.wrapped_dek, k.wrapped_by, k.wrapper_key_no,
                                    k.wrapper_fingerprint, k.signature, pk.sign_pub AS wrapper_sign_pub, pk.ecdh_pub AS wrapper_ecdh_pub,
                                    u.username AS wrapper_name,
                                    EXISTS (SELECT 1 FROM world_member m WHERE m.world_id = k.world_id AND m.user_id = k.wrapped_by AND m.role = 'owner') AS wrapper_is_owner
                               FROM world_key k
                               JOIN user_public_key pk ON pk.user_id = k.wrapped_by AND pk.key_no = k.wrapper_key_no
                               JOIN app_user u ON u.id = k.wrapped_by
                              WHERE k.world_id = :w AND k.user_id = app_uid() ORDER BY k.key_version""", w=w)
    return [_wk(r) for r in rs]


class WrapIn(BaseModel):
    user_id: uuid.UUID
    key_version: int
    recipient_key_no: int
    ephemeral_pub: str
    wrapped_dek: str
    wrapper_key_no: int
    wrapper_fingerprint: str
    signature: str


@router.post("/worlds/{w}/keys")
async def put_world_key(w: uuid.UUID, body: WrapIn, request: Request, c: AsyncConnection = Depends(conn),
                        p: Principal = Depends(principal)):
    """所有者手动"授权正文"：浏览器用对方公钥包裹 DEK 并签名后上传（不做自动包裹）【R2】。"""
    await require_role(c, w, "owner")
    await db.execute(c, """INSERT INTO world_key (world_id, user_id, key_version, recipient_key_no, ephemeral_pub, wrapped_dek,
                                                  wrapped_by, wrapper_key_no, wrapper_fingerprint, signature)
                           VALUES (:w, :u, :kv, :rk, :ep, :wd, :me, :wk, :wf, :sg)
                           ON CONFLICT (world_id, user_id, key_version) DO NOTHING""",
                     w=w, u=body.user_id, kv=body.key_version, rk=body.recipient_key_no, ep=b64d(body.ephemeral_pub),
                     wd=b64d(body.wrapped_dek), me=p.user_id, wk=body.wrapper_key_no, wf=body.wrapper_fingerprint,
                     sg=b64d(body.signature))
    if body.user_id != p.user_id:
        await db.execute(c, "SELECT notify(:u, :w, 'key_granted', '所有者已授权你读取正文', :l)", u=body.user_id, w=w, l=f"/w/{w}")
    await audit(c, "world.key_grant", f"{w}:{body.user_id}:v{body.key_version}", request)
    return {"ok": True}


@router.delete("/worlds/{w}/keys/{uid}")
async def drop_world_key(w: uuid.UUID, uid: uuid.UUID, c: AsyncConnection = Depends(conn)):
    """成员换了密钥对：旧包裹作废，需重新核对安全码后再授权。"""
    await require_role(c, w, "owner")
    await db.execute(c, "DELETE FROM world_key WHERE world_id = :w AND user_id = :u", w=w, u=uid)
    return {"ok": True}


# ---------------- 密钥轮换（6.2、N19、K6、J5）----------------
@router.post("/worlds/{w}/rotation/begin")
async def rotation_begin(w: uuid.UUID, request: Request, c: AsyncConnection = Depends(conn)):
    v = await db.scalar(c, "SELECT begin_rotation(:w)", w=w)
    await audit(c, "world.rotation_begin", f"{w}:v{v}", request)
    return {"to_version": v}


@router.post("/worlds/{w}/rotation/finish")
async def rotation_finish(w: uuid.UUID, request: Request, c: AsyncConnection = Depends(conn)):
    await db.execute(c, "SELECT finish_rotation(:w)", w=w)
    await db.execute(c, "SELECT pg_notify('key_rotated', :w)", w=str(w))
    await audit(c, "world.rotation_finish", str(w), request)
    return {"ok": True}


@router.post("/worlds/{w}/rotation/cancel")
async def rotation_cancel(w: uuid.UUID, request: Request, c: AsyncConnection = Depends(conn)):
    await db.execute(c, "SELECT cancel_rotation(:w)", w=w)
    await audit(c, "world.rotation_cancel", str(w), request)
    return {"ok": True}


@router.get("/worlds/{w}/rotation/todo")
async def rotation_todo(w: uuid.UUID, c: AsyncConnection = Depends(conn)):
    """轮换进度：还没换成新版本的密文清单（断点续做）。"""
    await require_role(c, w, "owner")
    tv = await db.scalar(c, "SELECT (rotation->>'to_version')::int FROM world WHERE id = :w", w=w)
    if tv is None:
        return {"to_version": None}
    return {
        "to_version": tv,
        "chapters": await db.rows(c, """SELECT id, book_id, version, body_rev, key_version FROM chapter
                                        WHERE world_id = :w AND (body_cipher IS NOT NULL OR summary_cipher IS NOT NULL) AND key_version <> :tv""", w=w, tv=tv),
        "revisions": await db.rows(c, """SELECT chapter_id, version, key_version FROM chapter_revision
                                         WHERE world_id = :w AND body_cipher IS NOT NULL AND key_version <> :tv LIMIT 2000""", w=w, tv=tv),
        "events": await db.rows(c, """SELECT id, version FROM event WHERE world_id = :w AND summary_cipher IS NOT NULL AND summary_key_version <> :tv""", w=w, tv=tv),
        "states": await db.rows(c, """SELECT entity_id, chapter_id FROM entity_state WHERE world_id = :w AND note_cipher IS NOT NULL AND note_key_version <> :tv""", w=w, tv=tv),
        "members_without_key": await db.rows(c, """SELECT m.user_id FROM world_member m WHERE m.world_id = :w AND NOT EXISTS
                                                   (SELECT 1 FROM world_key k WHERE k.world_id = :w AND k.user_id = m.user_id AND k.key_version = :tv)""", w=w, tv=tv),
    }


class ReencIn(BaseModel):
    cipher: str
    nonce: str
    key_version: int


@router.put("/worlds/{w}/rotation/revisions/{chapter_id}/{ver}")
async def reencrypt_revision(w: uuid.UUID, chapter_id: uuid.UUID, ver: int, body: ReencIn, c: AsyncConnection = Depends(conn)):
    await require_role(c, w, "owner")
    n = await db.execute(c, """UPDATE chapter_revision SET body_cipher = :c, body_nonce = :n, key_version = :kv
                               WHERE world_id = :w AND chapter_id = :ch AND version = :v""",
                         c=b64d(body.cipher), n=b64d(body.nonce), kv=body.key_version, w=w, ch=chapter_id, v=ver)
    if not n:
        raise not_found("修订版本")
    return {"ok": True}


@router.put("/worlds/{w}/rotation/events/{eid}")
async def reencrypt_event(w: uuid.UUID, eid: uuid.UUID, body: ReencIn, c: AsyncConnection = Depends(conn)):
    await require_role(c, w, "owner")
    await db.execute(c, """UPDATE event SET summary_cipher = :c, summary_nonce = :n, summary_key_version = :kv
                           WHERE world_id = :w AND id = :id""", c=b64d(body.cipher), n=b64d(body.nonce), kv=body.key_version, w=w, id=eid)
    return {"ok": True}


@router.put("/worlds/{w}/rotation/states/{entity_id}/{chapter_id}")
async def reencrypt_state(w: uuid.UUID, entity_id: uuid.UUID, chapter_id: uuid.UUID, body: ReencIn, c: AsyncConnection = Depends(conn)):
    await require_role(c, w, "owner")
    await db.execute(c, """UPDATE entity_state SET note_cipher = :c, note_nonce = :n, note_key_version = :kv
                           WHERE world_id = :w AND entity_id = :e AND chapter_id = :ch""",
                     c=b64d(body.cipher), n=b64d(body.nonce), kv=body.key_version, w=w, e=entity_id, ch=chapter_id)
    return {"ok": True}


# ---------------- 清除世界（J3：owner 申请，24 小时等待期，可取消）----------------
@router.post("/worlds/{w}/purge")
async def request_purge(w: uuid.UUID, request: Request, c: AsyncConnection = Depends(conn), p: Principal = Depends(principal)):
    await require_role(c, w, "owner")
    jid = uuid.uuid4()
    await db.execute(c, "INSERT INTO job (id, world_id, kind, created_by) VALUES (:id, :w, 'purge_world', :u)", id=jid, w=w, u=p.user_id)
    await db.execute(c, "UPDATE world SET archived_at = coalesce(archived_at, now()) WHERE id = :w", w=w)
    await audit(c, "world.delete_request", str(w), request)
    return {"job_id": str(jid), "runs_after": (datetime.now(timezone.utc) + timedelta(hours=24)).isoformat()}


@router.post("/worlds/{w}/purge/{jid}/cancel")
async def cancel_purge(w: uuid.UUID, jid: uuid.UUID, request: Request, c: AsyncConnection = Depends(conn)):
    await require_role(c, w, "owner")
    n = await db.execute(c, "UPDATE job SET status = 'cancelled' WHERE id = :id AND world_id = :w AND kind = 'purge_world' AND status = 'queued'",
                         id=jid, w=w)
    if not n:
        raise not_found("清除请求")
    await audit(c, "world.delete_cancel", str(w), request)
    return {"ok": True}
