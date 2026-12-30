"""章节：元数据 CRUD、正文上传（只收密文）、修订（R28）、段落哈希（R29）、插入/删除时平移章号（R20）。

正文密文的 AAD 含 body_rev（6.2）：body_rev 只由客户端在正文变化时 +1，服务端不会改它。
修订的密文：客户端可以在 revision_cipher / revision_nonce 里另传一份以修订版本号（响应里的 next_revision_version）做 AAD 的密文；
没传时服务端存的是同一份正文密文（此时只有按正文 AAD 解得开）。明文世界直接存 body_plain。
"""
from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, Header, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncConnection

from .. import crud, db
from ..deps import conn, require_role, version_header, world_role
from ..errors import ApiError, bad_request, conflict, not_found
from ..security import b64d
from ..services import revisions, textindex

router = APIRouter(tags=["chapters"])

META = ["volume", "no", "title", "outline", "hook", "requirements", "pov_entity", "target_words", "world_year"]
COLS = ["id", "world_id", "book_id", "volume", "no", "title", "outline", "hook", "requirements", "pov_entity", "target_words",
        "world_year", "word_count", "body_rev", "body_hash", "key_version", "version", "created_at", "updated_at", "deleted_at"]
BODY_COLS = ["body_cipher", "body_nonce", "body_plain", "summary_cipher"]
SEL = ", ".join(COLS)
SEL_FULL = ", ".join(COLS + BODY_COLS)
HAS_BODY = "(body_cipher IS NOT NULL OR body_plain IS NOT NULL) AS has_body"
# 摘要模式（fields=brief）：列表只要标题、字数等短字段；章纲、钩子只给前 120 字预览（*_preview），
# 完整内容按需 GET /chapters/{id}。预览字段用新名字，避免前端把截断的文字当原文保存回去。
PREVIEW = 120
SEL_BRIEF = ("id, world_id, book_id, volume, no, title, pov_entity, target_words, word_count, key_version, version, updated_at, "
             f"left(outline, {PREVIEW}) AS outline_preview, char_length(outline) AS outline_len, "
             f"left(hook, {PREVIEW}) AS hook_preview")
# 名单模式（fields=min）：下拉、章号范围这类只要章号标题的地方，连预览也不带
SEL_MIN = "id, book_id, volume, no, title, word_count, version"
CHAPTER = crud.Resource("chapter", META, read_cols=COLS, label="章节", casts={"requirements": "text[]"})


class ChapterIn(BaseModel):
    book_id: uuid.UUID
    no: int | None = Field(None, ge=1)
    volume: int | None = None
    title: str | None = None
    outline: str | None = None
    hook: str | None = None
    requirements: list[str] = []
    pov_entity: uuid.UUID | None = None
    target_words: int | None = Field(None, ge=0)
    world_year: int | None = None
    insert: bool = False          # no 已被占用时：True = 把它和之后的章节整体后移一位再插入


class ChapterPatch(BaseModel):
    volume: int | None = None
    no: int | None = Field(None, ge=1)
    title: str | None = None
    outline: str | None = None
    hook: str | None = None
    requirements: list[str] | None = None
    pov_entity: uuid.UUID | None = None
    target_words: int | None = Field(None, ge=0)
    world_year: int | None = None


async def _tsv(c: AsyncConnection, w: uuid.UUID, title: str | None, outline: str | None, plain: str | None) -> str:
    return " ".join(await textindex.tokenize(c, w, " ".join(x for x in (title, outline, plain) if x)))


async def _get(c: AsyncConnection, w: uuid.UUID, cid: uuid.UUID, full: bool = False, deleted: bool = False) -> dict:
    row = await db.one(c, f"SELECT {SEL_FULL if full else SEL}, {HAS_BODY} FROM chapter WHERE world_id = :w AND id = :id", w=w, id=cid)
    if not row or (row["deleted_at"] and not deleted):
        raise not_found("章节")
    return crud.norm(row)


async def update_chapter_meta(c: AsyncConnection, w: uuid.UUID, cid: uuid.UUID, version: int | None, patch: dict) -> dict:
    """改元数据（并刷新 title+outline 的 search_tsv）。history 回滚也走这里。"""
    cur = await db.one(c, f"SELECT {SEL}, body_plain FROM chapter WHERE world_id = :w AND id = :id AND deleted_at IS NULL", w=w, id=cid)
    if not cur:
        raise not_found("章节")
    if version is not None and cur["version"] != version:
        raise conflict(await _get(c, w, cid))
    m = {k: patch[k] for k in META if k in patch}
    if not m:
        return await _get(c, w, cid)
    new = {**cur, **m}
    if new["requirements"] is None:
        new["requirements"] = []
    tsv = await _tsv(c, w, new["title"], new["outline"], cur["body_plain"])
    row = await db.one(c, f"""
        UPDATE chapter SET volume = :volume, no = :no, title = :title, outline = :outline, hook = :hook,
               requirements = CAST(:req AS text[]), pov_entity = :pov, target_words = :tw, world_year = :wy,
               search_tsv = to_tsvector('simple', :tsv)
         WHERE world_id = :w AND id = :id AND deleted_at IS NULL AND (CAST(:v AS int) IS NULL OR version = :v)
        RETURNING {SEL}""", w=w, id=cid, v=version, volume=new["volume"], no=new["no"], title=new["title"], outline=new["outline"],
                       hook=new["hook"], req=crud.pg_array(new["requirements"]), pov=new["pov_entity"], tw=new["target_words"],
                       wy=new["world_year"], tsv=tsv)
    if not row:
        raise conflict(await _get(c, w, cid))
    return crud.norm(row)


async def _check_book(c: AsyncConnection, w: uuid.UUID, book_id: uuid.UUID) -> None:
    if not await db.scalar(c, "SELECT 1 FROM book WHERE id = :b AND world_id = :w AND deleted_at IS NULL", b=book_id, w=w):
        raise bad_request("书不存在")


# ---------------- 列表与读取 ----------------
@router.get("/worlds/{w}/chapters")
async def list_chapters(w: uuid.UUID, book: uuid.UUID | None = None, volume: int | None = None, limit: int = Query(500, ge=1, le=500),
                        offset: int = Query(0, ge=0), fields: str = Query("full", pattern="^(full|brief|min)$"),
                        q: str | None = None, paged: bool = False, c: AsyncConnection = Depends(conn)):
    """不含正文（正文很大，单独 GET /chapters/{id}）。
    fields=brief：只返回短字段和章纲/钩子预览；paged=1：返回 {items, total, limit, offset}，供分页；q：按标题或章号筛选。"""
    await world_role(c, w)
    where, p = ["world_id = :w", "deleted_at IS NULL"], {"w": w, "lim": limit, "off": offset}
    if book:
        where.append("book_id = :b")
        p["b"] = book
    if volume is not None:
        where.append("volume = :v")
        p["v"] = volume
    if q and q.strip():
        where.append("(title ILIKE :like ESCAPE '\\' OR CAST(no AS text) = :qn)")
        p["like"] = f"%{crud.like_escape(q.strip())}%"
        p["qn"] = q.strip()
    cond = " AND ".join(where)
    sel = {"brief": SEL_BRIEF, "min": SEL_MIN}.get(fields, SEL)
    rs = await db.rows(c, f"SELECT {sel}, {HAS_BODY} FROM chapter WHERE {cond} ORDER BY book_id, no LIMIT :lim OFFSET :off", **p)
    items = [crud.norm(r) for r in rs]
    if not paged:
        return items
    total = await db.scalar(c, f"SELECT count(*) FROM chapter WHERE {cond}", **{k: v for k, v in p.items() if k not in ("lim", "off")})
    return {"items": items, "total": total, "limit": limit, "offset": offset}


@router.get("/worlds/{w}/chapters/{cid}")
async def get_chapter(w: uuid.UUID, cid: uuid.UUID, c: AsyncConnection = Depends(conn)):
    await world_role(c, w)
    row = await _get(c, w, cid, full=True)
    row["next_revision_version"] = await revisions.next_version(c, cid)
    return row


# ---------------- 新建、修改、删除、恢复 ----------------
@router.post("/worlds/{w}/chapters")
async def create_chapter(w: uuid.UUID, body: ChapterIn, c: AsyncConnection = Depends(conn)):
    await require_role(c, w, "editor")
    await _check_book(c, w, body.book_id)
    no = body.no
    vol = None
    if body.volume is not None:
        vol = await db.one(c, """SELECT id, lower(chapters) AS a, upper(chapters) AS b FROM outline_volume
                                 WHERE book_id = :b AND seq = :s AND deleted_at IS NULL""", b=body.book_id, s=body.volume)
        if not vol:
            raise bad_request(f"这本书没有第 {body.volume} 卷")
    if no is None and vol is not None:
        # 选了卷、没填章号：接在这一卷最后一章后面；后面已有章节时插入（后续章号顺延）
        top = await db.scalar(c, "SELECT max(no) FROM chapter WHERE book_id = :b AND deleted_at IS NULL AND no >= :a AND (CAST(:z AS int) IS NULL OR no < :z)",
                              b=body.book_id, a=vol["a"], z=vol["b"])
        no = (top + 1) if top is not None else vol["a"]
        if await db.scalar(c, "SELECT 1 FROM chapter WHERE book_id = :b AND no = :n AND deleted_at IS NULL", b=body.book_id, n=no):
            body.insert = True
    if no is None:
        no = await db.scalar(c, "SELECT coalesce(max(no), 0) + 1 FROM chapter WHERE book_id = :b AND deleted_at IS NULL", b=body.book_id)
    elif await db.scalar(c, "SELECT 1 FROM chapter WHERE book_id = :b AND no = :n AND deleted_at IS NULL", b=body.book_id, n=no):
        if not body.insert:
            raise ApiError(409, "duplicate", f"第 {no} 章已存在；要插入请带 insert=true", {"no": no})
        await db.execute(c, "SELECT chapter_shift(:b, :f, 1)", b=body.book_id, f=no)
        # 卷的章节范围跟着顺延。新章属于哪一卷（vid）决定边界：插在某卷末尾时，那一卷的结束章 +1，下一卷整体后移
        await db.execute(c, """UPDATE outline_volume v SET chapters = int4range(
                                   lower(chapters) + CASE WHEN lower(chapters) > :n OR (lower(chapters) = :n AND v.id IS DISTINCT FROM CAST(:vid AS uuid)) THEN 1 ELSE 0 END,
                                   CASE WHEN upper(chapters) IS NULL THEN NULL
                                        WHEN upper(chapters) > :n OR (upper(chapters) = :n AND v.id = CAST(:vid AS uuid)) THEN upper(chapters) + 1
                                        ELSE upper(chapters) END)
                               WHERE book_id = :b AND deleted_at IS NULL
                                 AND (lower(chapters) >= :n OR upper(chapters) IS NULL OR upper(chapters) >= :n)""",
                         b=body.book_id, n=no, vid=vol["id"] if vol else None)
    d = body.model_dump(exclude={"insert", "no", "book_id"})
    tsv = await _tsv(c, w, body.title, body.outline, None)
    row = await db.one(c, f"""
        INSERT INTO chapter (id, world_id, book_id, no, volume, title, outline, hook, requirements, pov_entity, target_words,
                             world_year, search_tsv)
        VALUES (:id, :w, :b, :no, :volume, :title, :outline, :hook, CAST(:req AS text[]), :pov, :tw, :wy, to_tsvector('simple', :tsv))
        RETURNING {SEL}""", id=uuid.uuid4(), w=w, b=body.book_id, no=no, volume=d["volume"], title=d["title"], outline=d["outline"],
                       hook=d["hook"], req=crud.pg_array(d["requirements"]), pov=d["pov_entity"], tw=d["target_words"],
                       wy=d["world_year"], tsv=tsv)
    if vol is not None and vol["b"] is not None and no >= vol["b"]:
        # 章号超出了这一卷的结束章：结束章往后放（不与下一卷重叠时）
        await db.execute(c, """UPDATE outline_volume SET chapters = int4range(lower(chapters), :e) WHERE id = :id
                                 AND NOT EXISTS (SELECT 1 FROM outline_volume o WHERE o.book_id = :b AND o.deleted_at IS NULL AND o.id <> :id
                                                   AND o.chapters && int4range(:s, :e))""", e=no + 1, s=vol["b"], id=vol["id"], b=body.book_id)
    return crud.norm(row)


@router.put("/worlds/{w}/chapters/{cid}")
async def put_chapter(w: uuid.UUID, cid: uuid.UUID, body: ChapterPatch, version: int = Depends(version_header),
                      c: AsyncConnection = Depends(conn)):
    await require_role(c, w, "editor")
    patch = body.model_dump(exclude_unset=True)
    if patch.get("no") is not None:
        cur = await _get(c, w, cid)
        clash = await db.scalar(c, "SELECT 1 FROM chapter WHERE book_id = :b AND no = :n AND deleted_at IS NULL AND id <> :id",
                                b=cur["book_id"], n=patch["no"], id=cid)
        if clash:
            raise ApiError(409, "duplicate", f"第 {patch['no']} 章已存在")
    patch = {k: v for k, v in patch.items() if not (v is None and k in ("no", "requirements"))}
    return await update_chapter_meta(c, w, cid, version, patch)


@router.delete("/worlds/{w}/chapters/{cid}")
async def delete_chapter(w: uuid.UUID, cid: uuid.UUID, shift: bool = True, if_match: str | None = Header(None),
                         c: AsyncConnection = Depends(conn)):
    """软删除；shift=true 时后面的章节章号前移一位。"""
    await require_role(c, w, "editor")
    cur = await _get(c, w, cid)
    await crud.soft_delete(c, CHAPTER, w, cid, crud.if_match(if_match))
    if shift:
        await db.execute(c, "SELECT chapter_shift(:b, :f, -1)", b=cur["book_id"], f=cur["no"] + 1)
    return {"ok": True, "shifted": shift}


async def restore_chapter_row(c: AsyncConnection, w: uuid.UUID, cid: uuid.UUID) -> dict:
    cur = await _get(c, w, cid, deleted=True)
    if not cur["deleted_at"]:
        raise not_found("回收站里的章节")
    if not await db.scalar(c, "SELECT 1 FROM book WHERE id = :b AND deleted_at IS NULL", b=cur["book_id"]):
        raise ApiError(409, "dependency_deleted", "这一章所属的书还在回收站里，先恢复书")
    if await db.scalar(c, "SELECT 1 FROM chapter WHERE book_id = :b AND no = :n AND deleted_at IS NULL", b=cur["book_id"], n=cur["no"]):
        await db.execute(c, "SELECT chapter_shift(:b, :f, 1)", b=cur["book_id"], f=cur["no"])
    return await crud.restore(c, CHAPTER, w, cid)


@router.post("/worlds/{w}/chapters/{cid}/restore")
async def restore_chapter(w: uuid.UUID, cid: uuid.UUID, c: AsyncConnection = Depends(conn)):
    await require_role(c, w, "editor")
    return await restore_chapter_row(c, w, cid)


# ---------------- 正文 ----------------
class BodyIn(BaseModel):
    body_cipher: str | None = None        # base64
    body_nonce: str | None = None
    key_version: int | None = None
    body_rev: int = Field(ge=0)
    body_hash: str | None = None
    body_plain: str | None = None
    word_count: int | None = Field(None, ge=0)
    autosave: bool = False
    revision_cipher: str | None = None
    revision_nonce: str | None = None


def _b64(s: str | None, what: str) -> bytes | None:
    if s is None:
        return None
    try:
        return b64d(s)
    except Exception:  # noqa: BLE001
        raise bad_request(f"{what} 不是合法的 base64")


@router.put("/worlds/{w}/chapters/{cid}/body")
async def put_body(w: uuid.UUID, cid: uuid.UUID, body: BodyIn, version: int = Depends(version_header),
                   c: AsyncConnection = Depends(conn)):
    await require_role(c, w, "editor")
    # 解除加密进行中（decryption 不为空）时按明文处理：浏览器把解密后的正文以 body_plain 上传
    encrypt = await db.scalar(c, "SELECT encrypt_body AND decryption IS NULL FROM world WHERE id = :w", w=w)
    cur = await db.one(c, f"SELECT {SEL}, body_cipher, body_plain FROM chapter WHERE world_id = :w AND id = :id AND deleted_at IS NULL",
                       w=w, id=cid)
    if not cur:
        raise not_found("章节")
    if cur["version"] != version:
        raise conflict(await _get(c, w, cid))
    if body.body_rev < cur["body_rev"]:
        raise ApiError(409, "stale_body_rev", "body_rev 比服务端的还旧，请先刷新", {"current": cur["body_rev"]})
    cipher = nonce = None
    plain = None
    if encrypt:
        if body.body_plain is not None:
            raise bad_request("这个世界正文加密，只能上传密文（body_cipher）")
        if not (body.body_cipher and body.body_nonce and body.key_version is not None and body.body_hash):
            raise bad_request("需要 body_cipher、body_nonce、key_version、body_hash")
        cipher, nonce = _b64(body.body_cipher, "body_cipher"), _b64(body.body_nonce, "body_nonce")
        if len(nonce or b"") != 12:
            raise bad_request("body_nonce 必须是 12 字节")
        changed = body.body_hash != cur["body_hash"]
        wc = body.word_count or 0
    else:
        if body.body_cipher is not None or body.body_nonce is not None:
            raise bad_request("这个世界没有开启正文加密，请用 body_plain")
        plain = body.body_plain if body.body_plain is not None else ""
        changed = plain != (cur["body_plain"] or "")
        wc = body.word_count if body.word_count is not None else len("".join(plain.split()))
    tsv = await _tsv(c, w, cur["title"], cur["outline"], plain)
    row = await db.one(c, f"""
        UPDATE chapter SET body_cipher = :bc, body_nonce = :bn, body_plain = :bp, key_version = :kv, body_hash = :bh,
               body_rev = :br, word_count = :wc, search_tsv = to_tsvector('simple', :tsv)
         WHERE world_id = :w AND id = :id AND deleted_at IS NULL AND version = :v
        RETURNING {SEL}""", w=w, id=cid, v=version, bc=cipher, bn=nonce, bp=plain, kv=body.key_version if encrypt else None,
                       bh=body.body_hash, br=body.body_rev, wc=wc, tsv=tsv)
    if not row:
        raise conflict(await _get(c, w, cid))
    # R28：手动保存都留一版；自动保存只在内容变化且距上一版 ≥ 10 分钟时留一版
    rev_no = None
    if await revisions.should_keep(c, cid, autosave=body.autosave, changed=changed):
        rev_no = await revisions.next_version(c, cid)
        if encrypt:
            rc = _b64(body.revision_cipher, "revision_cipher") or cipher
            rn = _b64(body.revision_nonce, "revision_nonce") or nonce
            await db.execute(c, """INSERT INTO chapter_revision (world_id, chapter_id, version, body_cipher, body_nonce, key_version)
                                   VALUES (:w, :c, :v, :bc, :bn, :kv)""", w=w, c=cid, v=rev_no, bc=rc, bn=rn, kv=body.key_version)
        else:
            await db.execute(c, "INSERT INTO chapter_revision (world_id, chapter_id, version, body_plain) VALUES (:w, :c, :v, :p)",
                             w=w, c=cid, v=rev_no, p=plain)
        await revisions.prune_chapter(c, cid)
    out = crud.norm(row)
    out["revision_version"] = rev_no
    out["next_revision_version"] = await revisions.next_version(c, cid)
    return out


# ---------------- 修订 ----------------
@router.get("/worlds/{w}/chapters/{cid}/revisions")
async def list_revisions(w: uuid.UUID, cid: uuid.UUID, c: AsyncConnection = Depends(conn)):
    await world_role(c, w)
    await _get(c, w, cid, deleted=True)
    return await db.rows(c, """SELECT version, key_version, created_at, (body_cipher IS NOT NULL) AS encrypted
                                 FROM chapter_revision WHERE world_id = :w AND chapter_id = :c ORDER BY version DESC""", w=w, c=cid)


@router.get("/worlds/{w}/chapters/{cid}/revisions/{ver}")
async def get_revision(w: uuid.UUID, cid: uuid.UUID, ver: int, c: AsyncConnection = Depends(conn)):
    await world_role(c, w)
    row = await db.one(c, """SELECT chapter_id, version, body_cipher, body_nonce, body_plain, key_version, created_at FROM chapter_revision
                              WHERE world_id = :w AND chapter_id = :c AND version = :v""", w=w, c=cid, v=ver)
    if not row:
        raise not_found("修订版本")
    return crud.norm(row)


# ---------------- 段落哈希 ----------------
class ParaHashIn(BaseModel):
    hashes: list[str] = Field(max_length=20000)     # 每段一个 base64（HMAC，服务端看不出内容）
    version: int | None = Field(None, ge=0)         # 默认取章节当前 body_rev


def _bytea_array(items: list[bytes]) -> str:
    return "{" + ",".join('"\\\\x' + b.hex() + '"' for b in items) + "}"


@router.put("/worlds/{w}/chapters/{cid}/para-hash")
async def put_para_hash(w: uuid.UUID, cid: uuid.UUID, body: ParaHashIn, c: AsyncConnection = Depends(conn)):
    await require_role(c, w, "editor")
    ch = await _get(c, w, cid)
    ver = body.version if body.version is not None else ch["body_rev"]
    hs = [_b64(h, "hashes") or b"" for h in body.hashes]
    await db.execute(c, """INSERT INTO chapter_para_hash (world_id, chapter_id, version, hashes)
                           VALUES (:w, :c, :v, CAST(:h AS bytea[]))
                           ON CONFLICT (chapter_id, version) DO UPDATE SET hashes = EXCLUDED.hashes""",
                     w=w, c=cid, v=ver, h=_bytea_array(hs))
    await db.execute(c, "DELETE FROM chapter_para_hash WHERE chapter_id = :c AND version < :v - 5", c=cid, v=ver)   # 只留最近几版（owner 才删得掉）
    return {"chapter_id": str(cid), "version": ver, "count": len(hs)}


@router.get("/worlds/{w}/chapters/{cid}/para-hash")
async def get_para_hash(w: uuid.UUID, cid: uuid.UUID, c: AsyncConnection = Depends(conn)):
    await world_role(c, w)
    await _get(c, w, cid)
    row = await db.one(c, "SELECT version, hashes FROM chapter_para_hash WHERE chapter_id = :c ORDER BY version DESC LIMIT 1", c=cid)
    if not row:
        raise not_found("段落哈希")
    from ..security import b64e
    return {"version": row["version"], "hashes": [b64e(bytes(h)) for h in row["hashes"]]}
