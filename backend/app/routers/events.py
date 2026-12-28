"""事件、事件参与者 event_role、人物状态 entity_state、出场 appearance。

自然主键表（event_role、entity_state、appearance）一律 INSERT … ON CONFLICT DO UPDATE SET deleted_at = NULL（M8）。
"""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Header, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncConnection

from .. import crud, db
from ..deps import conn, require_role, version_header, world_role
from ..errors import ApiError, bad_request, not_found
from ..security import b64d

router = APIRouter(tags=["events"])

COLS = ["id", "world_id", "chapter_id", "title", "summary", "summary_key_version", "location_id", "seq",
        "version", "created_at", "updated_at", "deleted_at"]
EVENT = crud.Resource("event", ["chapter_id", "title", "summary", "location_id", "seq"], read_cols=COLS, label="事件",
                      order_by="seq, created_at")


def _bytes(s: str | None, what: str) -> bytes | None:
    if s is None:
        return None
    try:
        return b64d(s)
    except Exception:  # noqa: BLE001
        raise bad_request(f"{what} 不是合法的 base64")


class RoleIn(BaseModel):
    entity_id: uuid.UUID
    role: str = Field(min_length=1, max_length=30)


class EventIn(BaseModel):
    chapter_id: uuid.UUID
    title: str = Field(min_length=1, max_length=300)
    summary: str | None = None
    location_id: uuid.UUID | None = None
    seq: int = 0
    roles: list[RoleIn] = []
    summary_cipher: str | None = None          # AI 派生摘要（S 级），base64
    summary_nonce: str | None = None
    summary_key_version: int | None = None


class EventPatch(BaseModel):
    chapter_id: uuid.UUID | None = None
    title: str | None = Field(None, min_length=1, max_length=300)
    summary: str | None = None
    location_id: uuid.UUID | None = None
    seq: int | None = None
    summary_cipher: str | None = None
    summary_nonce: str | None = None
    summary_key_version: int | None = None


async def _roles(c: AsyncConnection, w: uuid.UUID, ids: list[uuid.UUID]) -> dict[uuid.UUID, list[dict]]:
    if not ids:
        return {}
    rs = await db.rows(c, """SELECT er.event_id, er.entity_id, er.role, e.name, e.type FROM event_role er
                               JOIN entity e ON e.id = er.entity_id
                              WHERE er.world_id = :w AND er.deleted_at IS NULL AND er.event_id = ANY(CAST(:ids AS uuid[]))
                              ORDER BY er.role, e.name""", w=w, ids=crud.pg_array(ids))
    out: dict[uuid.UUID, list[dict]] = {}
    for r in rs:
        out.setdefault(r["event_id"], []).append({"entity_id": r["entity_id"], "role": r["role"], "name": r["name"], "type": r["type"]})
    return out


async def _full(c: AsyncConnection, w: uuid.UUID, rows: list[dict]) -> list[dict]:
    roles = await _roles(c, w, [r["id"] for r in rows])
    return [{**r, "roles": roles.get(r["id"], [])} for r in rows]


async def _check_chapter(c: AsyncConnection, w: uuid.UUID, cid: uuid.UUID) -> None:
    if not await db.scalar(c, "SELECT 1 FROM chapter WHERE id = :c AND world_id = :w AND deleted_at IS NULL", c=cid, w=w):
        raise bad_request("章节不存在")


async def _upsert_role(c: AsyncConnection, w: uuid.UUID, eid: uuid.UUID, r: RoleIn) -> None:
    if not await db.scalar(c, "SELECT 1 FROM entity WHERE id = :e AND world_id = :w AND deleted_at IS NULL", e=r.entity_id, w=w):
        raise bad_request("参与者设定不存在")
    await db.execute(c, """INSERT INTO event_role (world_id, event_id, entity_id, role) VALUES (:w, :ev, :en, :r)
                           ON CONFLICT (event_id, entity_id, role) DO UPDATE SET deleted_at = NULL""",
                     w=w, ev=eid, en=r.entity_id, r=r.role)


@router.get("/worlds/{w}/events")
async def list_events(w: uuid.UUID, chapter: uuid.UUID | None = None, book: uuid.UUID | None = None, entity: uuid.UUID | None = None,
                      limit: int = Query(200, ge=1, le=500), c: AsyncConnection = Depends(conn)):
    await world_role(c, w)
    where, p = ["ev.world_id = :w", "ev.deleted_at IS NULL"], {"w": w, "lim": limit}
    if chapter:
        where.append("ev.chapter_id = :ch")
        p["ch"] = chapter
    if book:
        where.append("ch.book_id = :b")
        p["b"] = book
    if entity:
        where.append("EXISTS (SELECT 1 FROM event_role er WHERE er.event_id = ev.id AND er.entity_id = :e AND er.deleted_at IS NULL)")
        p["e"] = entity
    rs = await db.rows(c, f"""SELECT {', '.join('ev.' + x for x in COLS)}, ch.no AS chapter_no, ch.book_id
                               FROM event ev JOIN chapter ch ON ch.id = ev.chapter_id
                              WHERE {' AND '.join(where)} ORDER BY ch.book_id, ch.no, ev.seq LIMIT :lim""", **p)
    return [crud.norm(r) for r in await _full(c, w, rs)]


@router.post("/worlds/{w}/events")
async def create_event(w: uuid.UUID, body: EventIn, c: AsyncConnection = Depends(conn)):
    await require_role(c, w, "editor")
    await _check_chapter(c, w, body.chapter_id)
    eid = uuid.uuid4()
    await db.execute(c, """INSERT INTO event (id, world_id, chapter_id, title, summary, location_id, seq, summary_cipher, summary_nonce, summary_key_version)
                           VALUES (:id, :w, :ch, :t, :s, :l, :q, :sc, :sn, :sk)""",
                     id=eid, w=w, ch=body.chapter_id, t=body.title, s=body.summary, l=body.location_id, q=body.seq,
                     sc=_bytes(body.summary_cipher, "summary_cipher"), sn=_bytes(body.summary_nonce, "summary_nonce"),
                     sk=body.summary_key_version)
    for r in body.roles:
        await _upsert_role(c, w, eid, r)
    return await get_event(w, eid, c)


@router.get("/worlds/{w}/events/{eid}")
async def get_event(w: uuid.UUID, eid: uuid.UUID, c: AsyncConnection = Depends(conn)):
    await world_role(c, w)
    row = await crud.get(c, EVENT, w, eid)
    return (await _full(c, w, [row]))[0]


@router.put("/worlds/{w}/events/{eid}")
async def update_event(w: uuid.UUID, eid: uuid.UUID, body: EventPatch, version: int = Depends(version_header),
                       c: AsyncConnection = Depends(conn)):
    await require_role(c, w, "editor")
    d = body.model_dump(exclude_unset=True)
    for k in ("chapter_id", "title", "seq"):
        if k in d and d[k] is None:
            d.pop(k)
    if "chapter_id" in d:
        await _check_chapter(c, w, d["chapter_id"])
    cipher = {k: d.pop(k) for k in ("summary_cipher", "summary_nonce", "summary_key_version") if k in d}
    row = await crud.update(c, EVENT, w, eid, version, d)
    if cipher:     # 密文列不在 crud 的可写列表里（也不会出现在读取列里），单独写；这次写入会再 +1 版本
        await db.execute(c, "UPDATE event SET summary_cipher = :sc, summary_nonce = :sn, summary_key_version = :sk WHERE id = :id AND world_id = :w",
                         sc=_bytes(cipher.get("summary_cipher"), "summary_cipher"), sn=_bytes(cipher.get("summary_nonce"), "summary_nonce"),
                         sk=cipher.get("summary_key_version"), id=eid, w=w)
    return (await _full(c, w, [await crud.get(c, EVENT, w, eid)]))[0]


@router.delete("/worlds/{w}/events/{eid}")
async def delete_event(w: uuid.UUID, eid: uuid.UUID, if_match: str | None = Header(None), c: AsyncConnection = Depends(conn)):
    await require_role(c, w, "editor")
    await crud.soft_delete(c, EVENT, w, eid, crud.if_match(if_match))
    return {"ok": True}


@router.post("/worlds/{w}/events/{eid}/restore")
async def restore_event(w: uuid.UUID, eid: uuid.UUID, c: AsyncConnection = Depends(conn)):
    await require_role(c, w, "editor")
    return await crud.restore(c, EVENT, w, eid)


@router.put("/worlds/{w}/events/{eid}/roles")
async def put_role(w: uuid.UUID, eid: uuid.UUID, body: RoleIn, c: AsyncConnection = Depends(conn)):
    await require_role(c, w, "editor")
    await crud.get(c, EVENT, w, eid)
    await _upsert_role(c, w, eid, body)
    return {"ok": True}


@router.delete("/worlds/{w}/events/{eid}/roles")
async def delete_role(w: uuid.UUID, eid: uuid.UUID, entity_id: uuid.UUID, role: str, c: AsyncConnection = Depends(conn)):
    await require_role(c, w, "editor")
    n = await db.execute(c, """UPDATE event_role SET deleted_at = now() WHERE world_id = :w AND event_id = :ev AND entity_id = :en
                                  AND role = :r AND deleted_at IS NULL""", w=w, ev=eid, en=entity_id, r=role)
    if not n:
        raise not_found("参与者")
    return {"ok": True}


# ---------------- 人物状态（挂在章节上）----------------
class StateIn(BaseModel):
    entity_id: uuid.UUID
    chapter_id: uuid.UUID
    attrs: dict = {}
    note: str | None = None
    note_cipher: str | None = None
    note_nonce: str | None = None
    note_key_version: int | None = None


STATE_COLS = "world_id, entity_id, chapter_id, attrs, note, note_key_version, deleted_at"


@router.get("/worlds/{w}/states")
async def list_states(w: uuid.UUID, entity: uuid.UUID | None = None, chapter: uuid.UUID | None = None, book: uuid.UUID | None = None,
                      c: AsyncConnection = Depends(conn)):
    await world_role(c, w)
    where, p = ["es.world_id = :w", "es.deleted_at IS NULL"], {"w": w}
    for col, val, name in (("es.entity_id", entity, "e"), ("es.chapter_id", chapter, "c"), ("ch.book_id", book, "b")):
        if val:
            where.append(f"{col} = :{name}")
            p[name] = val
    rs = await db.rows(c, f"""SELECT es.entity_id, es.chapter_id, es.attrs, es.note, es.note_key_version, ch.no AS chapter_no, ch.book_id
                               FROM entity_state es JOIN chapter ch ON ch.id = es.chapter_id
                              WHERE {' AND '.join(where)} ORDER BY ch.book_id, ch.no LIMIT 2000""", **p)
    return [crud.norm(r) for r in rs]


@router.put("/worlds/{w}/states")
async def put_state(w: uuid.UUID, body: StateIn, c: AsyncConnection = Depends(conn)):
    await require_role(c, w, "editor")
    if not await db.scalar(c, "SELECT 1 FROM entity WHERE id = :e AND world_id = :w AND deleted_at IS NULL", e=body.entity_id, w=w):
        raise bad_request("设定不存在")
    await _check_chapter(c, w, body.chapter_id)
    cipher = _bytes(body.note_cipher, "note_cipher")
    await db.execute(c, """INSERT INTO entity_state (world_id, entity_id, chapter_id, attrs, note, note_cipher, note_nonce, note_key_version)
                           VALUES (:w, :e, :c, CAST(:a AS jsonb), :n, :nc, :nn, :nk)
                           ON CONFLICT (entity_id, chapter_id) DO UPDATE SET deleted_at = NULL, attrs = EXCLUDED.attrs, note = EXCLUDED.note,
                                note_cipher = EXCLUDED.note_cipher, note_nonce = EXCLUDED.note_nonce, note_key_version = EXCLUDED.note_key_version""",
                     w=w, e=body.entity_id, c=body.chapter_id, a=body.attrs, n=body.note, nc=cipher,
                     nn=_bytes(body.note_nonce, "note_nonce"), nk=body.note_key_version if cipher else None)
    return crud.norm(await db.one(c, f"SELECT {STATE_COLS} FROM entity_state WHERE entity_id = :e AND chapter_id = :c",
                                  e=body.entity_id, c=body.chapter_id))


@router.delete("/worlds/{w}/states")
async def delete_state(w: uuid.UUID, entity_id: uuid.UUID, chapter_id: uuid.UUID, c: AsyncConnection = Depends(conn)):
    await require_role(c, w, "editor")
    n = await db.execute(c, "UPDATE entity_state SET deleted_at = now() WHERE world_id = :w AND entity_id = :e AND chapter_id = :c AND deleted_at IS NULL",
                         w=w, e=entity_id, c=chapter_id)
    if not n:
        raise not_found("状态")
    return {"ok": True}


# ---------------- 出场（int4range 不重叠；写入时合并重叠或相邻的区间，T12）----------------
class AppearanceIn(BaseModel):
    entity_id: uuid.UUID
    book_id: uuid.UUID
    chapters: list[int | None]
    role_note: str | None = None


@router.get("/worlds/{w}/appearances")
async def list_appearances(w: uuid.UUID, entity: uuid.UUID | None = None, book: uuid.UUID | None = None, c: AsyncConnection = Depends(conn)):
    await world_role(c, w)
    where, p = ["world_id = :w", "deleted_at IS NULL"], {"w": w}
    if entity:
        where.append("entity_id = :e")
        p["e"] = entity
    if book:
        where.append("book_id = :b")
        p["b"] = book
    rs = await db.rows(c, f"SELECT entity_id, book_id, chapters, role_note FROM appearance WHERE {' AND '.join(where)} ORDER BY book_id, chapters LIMIT 2000", **p)
    return [crud.norm(r) for r in rs]


@router.put("/worlds/{w}/appearances")
async def put_appearance(w: uuid.UUID, body: AppearanceIn, c: AsyncConnection = Depends(conn)):
    await require_role(c, w, "editor")
    rng = crud.range_text(body.chapters)
    if rng is None or rng == "[,)":
        raise bad_request("出场区间需要至少一端")
    a, b = (body.chapters + [None, None])[:2]
    if a is not None and b is not None and a >= b:
        raise bad_request("区间 [from, to) 要求 from < to")
    if not await db.scalar(c, "SELECT count(*) = 2 FROM (SELECT id FROM entity WHERE id = :e AND world_id = :w AND deleted_at IS NULL UNION ALL "
                              "SELECT id FROM book WHERE id = :b AND world_id = :w AND deleted_at IS NULL) x", e=body.entity_id, b=body.book_id, w=w):
        raise bad_request("设定或书不存在")
    near = await db.rows(c, """SELECT chapters FROM appearance WHERE entity_id = :e AND book_id = :b AND deleted_at IS NULL
                                  AND (chapters && CAST(:r AS int4range) OR chapters -|- CAST(:r AS int4range))""",
                         e=body.entity_id, b=body.book_id, r=rng)
    lo, hi = a, b
    for n in near:
        r = n["chapters"]
        lo = None if (lo is None or r.lower is None) else min(lo, r.lower)
        hi = None if (hi is None or r.upper is None) else max(hi, r.upper)
        await db.execute(
            c, "UPDATE appearance SET deleted_at = now() WHERE entity_id = :e AND book_id = :b AND chapters = CAST(:r AS int4range) AND deleted_at IS NULL",
            e=body.entity_id, b=body.book_id, r=crud.range_text([r.lower, r.upper]))
    merged = crud.range_text([lo, hi])
    await db.execute(c, """INSERT INTO appearance (world_id, entity_id, book_id, chapters, role_note)
                           VALUES (:w, :e, :b, CAST(:r AS int4range), :n)
                           ON CONFLICT (entity_id, book_id, chapters) DO UPDATE SET deleted_at = NULL, role_note = EXCLUDED.role_note""",
                     w=w, e=body.entity_id, b=body.book_id, r=merged, n=body.role_note)
    rows = await db.rows(c, "SELECT entity_id, book_id, chapters, role_note FROM appearance WHERE entity_id = :e AND book_id = :b AND deleted_at IS NULL ORDER BY chapters",
                         e=body.entity_id, b=body.book_id)
    return [crud.norm(r) for r in rows]


@router.delete("/worlds/{w}/appearances")
async def delete_appearance(w: uuid.UUID, entity_id: uuid.UUID, book_id: uuid.UUID, chapter: int, c: AsyncConnection = Depends(conn)):
    """删除包含某一章的那段出场区间。"""
    await require_role(c, w, "editor")
    n = await db.execute(c, """UPDATE appearance SET deleted_at = now() WHERE world_id = :w AND entity_id = :e AND book_id = :b
                                  AND chapters @> CAST(:n AS int) AND deleted_at IS NULL""", w=w, e=entity_id, b=book_id, n=chapter)
    if not n:
        raise not_found("出场记录")
    return {"ok": True}
