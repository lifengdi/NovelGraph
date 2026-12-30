"""伏笔：CRUD、伏笔链 foreshadow_step、相关设定 foreshadow_entity、看板（待回收 / 超期 / 已回收）。"""
from __future__ import annotations

import uuid
from typing import Literal

from fastapi import APIRouter, Depends, Header
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncConnection

from .. import crud, db
from ..deps import conn, require_role, version_header, world_role
from ..errors import ApiError, bad_request, not_found

router = APIRouter(tags=["foreshadows"])

COLS = ["id", "world_id", "title", "category", "importance", "description", "plant_note", "payoff_note", "tip", "book_id",
        "plant_chapter", "due_chapter", "plant_event", "payoff_event", "status", "version", "created_at", "updated_at", "deleted_at"]
# 看板/列表摘要模式：长文本只给预览，详情 GET /foreshadows/{id}
BRIEF_COLS = ["id", "world_id", "title", "category", "importance", "book_id", "plant_chapter", "due_chapter", "plant_event",
              "payoff_event", "status", "version", "created_at", "updated_at", "deleted_at"]
BRIEF_SEL = ", ".join("f." + x for x in BRIEF_COLS) + ", left(f.description, 120) AS description_preview, left(f.tip, 120) AS tip_preview"
WRITE = ["title", "category", "importance", "description", "plant_note", "payoff_note", "tip", "book_id", "plant_chapter",
         "due_chapter", "plant_event", "payoff_event", "status"]
FS = crud.Resource("foreshadow", WRITE, read_cols=COLS, label="伏笔")


class FsIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    category: str | None = None
    importance: Literal["一般", "重要", "核心"] | None = None
    description: str | None = None
    plant_note: str | None = None
    payoff_note: str | None = None
    tip: str | None = None
    book_id: uuid.UUID | None = None
    plant_chapter: int | None = None
    due_chapter: int | None = None
    plant_event: uuid.UUID | None = None
    payoff_event: uuid.UUID | None = None
    status: Literal["open", "paid", "dropped"] = "open"
    entity_ids: list[uuid.UUID] = []


class FsPatch(BaseModel):
    title: str | None = Field(None, min_length=1, max_length=200)
    category: str | None = None
    importance: Literal["一般", "重要", "核心"] | None = None
    description: str | None = None
    plant_note: str | None = None
    payoff_note: str | None = None
    tip: str | None = None
    book_id: uuid.UUID | None = None
    plant_chapter: int | None = None
    due_chapter: int | None = None
    plant_event: uuid.UUID | None = None
    payoff_event: uuid.UUID | None = None
    status: Literal["open", "paid", "dropped"] | None = None
    entity_ids: list[uuid.UUID] | None = None


async def _entities(c: AsyncConnection, w: uuid.UUID, ids: list[uuid.UUID]) -> dict[uuid.UUID, list[dict]]:
    if not ids:
        return {}
    rs = await db.rows(c, """SELECT fe.foreshadow_id, e.id, e.name, e.type FROM foreshadow_entity fe JOIN entity e ON e.id = fe.entity_id
                              WHERE fe.world_id = :w AND fe.deleted_at IS NULL AND e.deleted_at IS NULL
                                AND fe.foreshadow_id = ANY(CAST(:ids AS uuid[])) ORDER BY e.name""", w=w, ids=crud.pg_array(ids))
    out: dict[uuid.UUID, list[dict]] = {}
    for r in rs:
        out.setdefault(r["foreshadow_id"], []).append({"id": r["id"], "name": r["name"], "type": r["type"]})
    return out


async def _steps(c: AsyncConnection, w: uuid.UUID, ids: list[uuid.UUID]) -> dict[uuid.UUID, list[dict]]:
    if not ids:
        return {}
    rs = await db.rows(c, """SELECT id, foreshadow_id, chapter_no, kind, note FROM foreshadow_step
                              WHERE world_id = :w AND foreshadow_id = ANY(CAST(:ids AS uuid[])) ORDER BY chapter_no, kind""",
                       w=w, ids=crud.pg_array(ids))
    out: dict[uuid.UUID, list[dict]] = {}
    for r in rs:
        out.setdefault(r["foreshadow_id"], []).append(r)
    return out


async def _decorate(c: AsyncConnection, w: uuid.UUID, rows: list[dict]) -> list[dict]:
    ids = [r["id"] for r in rows]
    ents, steps = await _entities(c, w, ids), await _steps(c, w, ids)
    return [{**r, "entities": ents.get(r["id"], []), "steps": steps.get(r["id"], [])} for r in rows]


async def _set_entities(c: AsyncConnection, w: uuid.UUID, fid: uuid.UUID, ids: list[uuid.UUID]) -> None:
    ids = list(dict.fromkeys(ids))
    if ids:
        n = await db.scalar(c, "SELECT count(*) FROM entity WHERE world_id = :w AND deleted_at IS NULL AND id = ANY(CAST(:ids AS uuid[]))",
                            w=w, ids=crud.pg_array(ids))
        if n != len(ids):
            raise bad_request("有相关设定不存在")
    await db.execute(c, "UPDATE foreshadow_entity SET deleted_at = now() WHERE foreshadow_id = :f AND deleted_at IS NULL AND NOT (entity_id = ANY(CAST(:ids AS uuid[])))",
                     f=fid, ids=crud.pg_array(ids))
    for e in ids:
        await db.execute(c, """INSERT INTO foreshadow_entity (world_id, foreshadow_id, entity_id) VALUES (:w, :f, :e)
                               ON CONFLICT (foreshadow_id, entity_id) DO UPDATE SET deleted_at = NULL""", w=w, f=fid, e=e)


@router.get("/worlds/{w}/foreshadows")
async def list_foreshadows(w: uuid.UUID, status: str | None = None, book: uuid.UUID | None = None, entity: uuid.UUID | None = None,
                           brief: bool = False, c: AsyncConnection = Depends(conn)):
    await world_role(c, w)
    where, p = ["f.world_id = :w", "f.deleted_at IS NULL"], {"w": w}
    if status:
        where.append("f.status = :s")
        p["s"] = status
    if book:
        where.append("f.book_id = :b")
        p["b"] = book
    if entity:
        where.append("EXISTS (SELECT 1 FROM foreshadow_entity fe WHERE fe.foreshadow_id = f.id AND fe.entity_id = :e AND fe.deleted_at IS NULL)")
        p["e"] = entity
    sel = BRIEF_SEL if brief else ', '.join('f.' + x for x in COLS)
    rs = await db.rows(c, f"SELECT {sel} FROM foreshadow f WHERE {' AND '.join(where)} "
                          f"ORDER BY f.plant_chapter NULLS LAST, f.created_at LIMIT 2000", **p)
    return [crud.norm(r) for r in await _decorate(c, w, rs)]


@router.get("/worlds/{w}/foreshadows/board")
async def board(w: uuid.UUID, book: uuid.UUID | None = None, chapter: int | None = None, brief: bool = False,
                c: AsyncConnection = Depends(conn)):
    """看板：pending = 待回收（未到期），overdue = 超期（当前章 > 计划回收章），paid = 已回收。
    当前章默认取该书（或全部书）已有章节的最大章号。"""
    await world_role(c, w)
    if chapter is None:
        chapter = await db.scalar(c, """SELECT coalesce(max(no), 0) FROM chapter WHERE world_id = :w AND deleted_at IS NULL
                                         AND (CAST(:b AS uuid) IS NULL OR book_id = :b)""", w=w, b=book) or 0
    sel = BRIEF_SEL if brief else ', '.join('f.' + x for x in COLS)
    rs = await db.rows(c, f"""SELECT {sel} FROM foreshadow f
                               WHERE f.world_id = :w AND f.deleted_at IS NULL AND (CAST(:b AS uuid) IS NULL OR f.book_id = :b)
                               ORDER BY f.due_chapter NULLS LAST, f.plant_chapter NULLS LAST, f.created_at""", w=w, b=book)
    rs = [crud.norm(r) for r in await _decorate(c, w, rs)]
    out: dict = {"current_chapter": chapter, "pending": [], "overdue": [], "paid": [], "dropped": []}
    for r in rs:
        if r["status"] == "paid":
            out["paid"].append(r)
        elif r["status"] == "dropped":
            out["dropped"].append(r)
        elif r["due_chapter"] is not None and r["due_chapter"] < chapter:
            out["overdue"].append(r)
        else:
            out["pending"].append(r)
    out["counts"] = {k: len(out[k]) for k in ("pending", "overdue", "paid", "dropped")}
    return out


@router.post("/worlds/{w}/foreshadows")
async def create_foreshadow(w: uuid.UUID, body: FsIn, c: AsyncConnection = Depends(conn)):
    await require_role(c, w, "editor")
    row = await crud.create(c, FS, w, body.model_dump(exclude={"entity_ids"}))
    await _set_entities(c, w, row["id"], body.entity_ids)
    return (await _decorate(c, w, [row]))[0]


@router.get("/worlds/{w}/foreshadows/{fid}")
async def get_foreshadow(w: uuid.UUID, fid: uuid.UUID, c: AsyncConnection = Depends(conn)):
    await world_role(c, w)
    return (await _decorate(c, w, [await crud.get(c, FS, w, fid)]))[0]


@router.put("/worlds/{w}/foreshadows/{fid}")
async def update_foreshadow(w: uuid.UUID, fid: uuid.UUID, body: FsPatch, version: int = Depends(version_header),
                            c: AsyncConnection = Depends(conn)):
    await require_role(c, w, "editor")
    d = body.model_dump(exclude_unset=True)
    ents = d.pop("entity_ids", None)
    if d.get("title") is None:
        d.pop("title", None)
    if d.get("status") is None:
        d.pop("status", None)
    row = await crud.update(c, FS, w, fid, version, d)
    if ents is not None:
        await _set_entities(c, w, fid, ents)
    return (await _decorate(c, w, [row]))[0]


@router.delete("/worlds/{w}/foreshadows/{fid}")
async def delete_foreshadow(w: uuid.UUID, fid: uuid.UUID, if_match: str | None = Header(None), c: AsyncConnection = Depends(conn)):
    await require_role(c, w, "editor")
    await crud.soft_delete(c, FS, w, fid, crud.if_match(if_match))
    return {"ok": True}


@router.post("/worlds/{w}/foreshadows/{fid}/restore")
async def restore_foreshadow(w: uuid.UUID, fid: uuid.UUID, c: AsyncConnection = Depends(conn)):
    await require_role(c, w, "editor")
    return await crud.restore(c, FS, w, fid)


class EntitiesIn(BaseModel):
    entity_ids: list[uuid.UUID]


@router.put("/worlds/{w}/foreshadows/{fid}/entities")
async def put_fs_entities(w: uuid.UUID, fid: uuid.UUID, body: EntitiesIn, c: AsyncConnection = Depends(conn)):
    """整体设置相关设定（不在列表里的软删除，M8）。"""
    await require_role(c, w, "editor")
    await crud.get(c, FS, w, fid)
    await _set_entities(c, w, fid, body.entity_ids)
    return (await _entities(c, w, [fid])).get(fid, [])


# ---------------- 伏笔链 ----------------
class StepIn(BaseModel):
    chapter_no: int = Field(ge=1)
    kind: Literal["plant", "reinforce", "payoff"]
    note: str | None = None


@router.post("/worlds/{w}/foreshadows/{fid}/steps")
async def add_step(w: uuid.UUID, fid: uuid.UUID, body: StepIn, c: AsyncConnection = Depends(conn)):
    await require_role(c, w, "editor")
    await crud.get(c, FS, w, fid)
    return await db.one(c, """INSERT INTO foreshadow_step (id, world_id, foreshadow_id, chapter_no, kind, note)
                              VALUES (:id, :w, :f, :n, :k, :t) RETURNING id, foreshadow_id, chapter_no, kind, note""",
                        id=uuid.uuid4(), w=w, f=fid, n=body.chapter_no, k=body.kind, t=body.note)


@router.put("/worlds/{w}/foreshadows/{fid}/steps/{sid}")
async def update_step(w: uuid.UUID, fid: uuid.UUID, sid: uuid.UUID, body: StepIn, c: AsyncConnection = Depends(conn)):
    await require_role(c, w, "editor")
    row = await db.one(c, """UPDATE foreshadow_step SET chapter_no = :n, kind = :k, note = :t WHERE id = :id AND foreshadow_id = :f AND world_id = :w
                             RETURNING id, foreshadow_id, chapter_no, kind, note""", id=sid, f=fid, w=w, n=body.chapter_no, k=body.kind, t=body.note)
    if not row:
        raise not_found("伏笔节点")
    return row


@router.delete("/worlds/{w}/foreshadows/{fid}/steps/{sid}")
async def delete_step(w: uuid.UUID, fid: uuid.UUID, sid: uuid.UUID, c: AsyncConnection = Depends(conn)):
    """伏笔节点没有软删除列，是真删除；editor 经定义者函数 delete_foreshadow_step() 删除（009）。"""
    await require_role(c, w, "editor")
    if not await db.scalar(c, "SELECT 1 FROM foreshadow_step WHERE id = :id AND foreshadow_id = :f AND world_id = :w", id=sid, f=fid, w=w):
        raise not_found("伏笔节点")
    await db.scalar(c, "SELECT delete_foreshadow_step(:w, :id)", w=w, id=sid)
    return {"ok": True}
