"""书 CRUD（含总纲字段 core、theme、main_line、sub_lines、writing_rules）。"""
from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, Header
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncConnection

from .. import crud, db
from ..deps import conn, require_role, version_header, world_role
from ..errors import bad_request, not_found

router = APIRouter(tags=["books"])

COLS = ["id", "world_id", "name", "seq", "summary", "core", "theme", "main_line", "sub_lines", "writing_rules",
        "version", "created_at", "updated_at", "deleted_at"]
BOOK = crud.Resource("book", ["name", "seq", "summary", "core", "theme", "main_line", "sub_lines", "writing_rules"], read_cols=COLS,
                     label="书", order_by="seq, created_at", casts={"writing_rules": "text[]"})


class BookIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    seq: int | None = None
    summary: str | None = None
    core: str | None = None
    theme: str | None = None
    main_line: str | None = None
    sub_lines: list[dict[str, Any]] = []
    writing_rules: list[str] = []


class BookPatch(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=200)
    seq: int | None = None
    summary: str | None = None
    core: str | None = None
    theme: str | None = None
    main_line: str | None = None
    sub_lines: list[dict[str, Any]] | None = None
    writing_rules: list[str] | None = None


def _prep(d: dict) -> dict:
    d = dict(d)
    if d.get("writing_rules") is not None:
        d["writing_rules"] = crud.pg_array(d["writing_rules"])
    if "sub_lines" in d and d["sub_lines"] is None:
        d.pop("sub_lines")
    for k in ("name", "seq", "writing_rules"):
        if k in d and d[k] is None:
            d.pop(k)
    return d


@router.get("/worlds/{w}/books")
async def list_books(w: uuid.UUID, c: AsyncConnection = Depends(conn)):
    await world_role(c, w)
    rs = await db.rows(c, f"""
        SELECT {', '.join('b.' + x for x in COLS)},
               (SELECT count(*) FROM chapter ch WHERE ch.book_id = b.id AND ch.deleted_at IS NULL) AS n_chapters,
               (SELECT coalesce(sum(word_count), 0) FROM chapter ch WHERE ch.book_id = b.id AND ch.deleted_at IS NULL) AS words
          FROM book b WHERE b.world_id = :w AND b.deleted_at IS NULL ORDER BY b.seq, b.created_at""", w=w)
    return [crud.norm(r) for r in rs]


@router.post("/worlds/{w}/books")
async def create_book(w: uuid.UUID, body: BookIn, c: AsyncConnection = Depends(conn)):
    await require_role(c, w, "editor")
    d = body.model_dump()
    if d["seq"] is None:
        d["seq"] = await db.scalar(c, "SELECT coalesce(max(seq), 0) + 1 FROM book WHERE world_id = :w AND deleted_at IS NULL", w=w)
    return await crud.create(c, BOOK, w, _prep(d))


@router.get("/worlds/{w}/books/{bid}")
async def get_book(w: uuid.UUID, bid: uuid.UUID, c: AsyncConnection = Depends(conn)):
    await world_role(c, w)
    return await crud.get(c, BOOK, w, bid)


@router.put("/worlds/{w}/books/{bid}")
async def update_book(w: uuid.UUID, bid: uuid.UUID, body: BookPatch, version: int = Depends(version_header),
                      c: AsyncConnection = Depends(conn)):
    await require_role(c, w, "editor")
    return await crud.update(c, BOOK, w, bid, version, _prep(body.model_dump(exclude_unset=True)))


@router.delete("/worlds/{w}/books/{bid}")
async def delete_book(w: uuid.UUID, bid: uuid.UUID, if_match: str | None = Header(None), c: AsyncConnection = Depends(conn)):
    """软删除书，书里的章节一起进回收站（deleted_at 与书相同，恢复书时据此一起恢复）。"""
    await require_role(c, w, "editor")
    await crud.soft_delete(c, BOOK, w, bid, crud.if_match(if_match))
    n = await db.execute(c, """UPDATE chapter SET deleted_at = (SELECT deleted_at FROM book WHERE id = :b)
                                WHERE world_id = :w AND book_id = :b AND deleted_at IS NULL""", w=w, b=bid)
    return {"ok": True, "chapters": n}


async def restore_book_row(c: AsyncConnection, w: uuid.UUID, bid: uuid.UUID) -> dict:
    """恢复书，以及和书同一时刻进回收站的章节（之前单独删掉的章节不动）。"""
    at = await db.scalar(c, "SELECT deleted_at FROM book WHERE world_id = :w AND id = :b AND deleted_at IS NOT NULL", w=w, b=bid)
    if at is None:
        raise not_found("回收站里的书")
    row = await crud.restore(c, BOOK, w, bid)
    row["chapters_restored"] = await db.execute(c, "UPDATE chapter SET deleted_at = NULL WHERE world_id = :w AND book_id = :b AND deleted_at = :t",
                                                w=w, b=bid, t=at)
    return row


@router.post("/worlds/{w}/books/{bid}/restore")
async def restore_book(w: uuid.UUID, bid: uuid.UUID, c: AsyncConnection = Depends(conn)):
    await require_role(c, w, "editor")
    return await restore_book_row(c, w, bid)
