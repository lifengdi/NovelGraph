"""大纲：卷 outline_volume、分段 outline_arc、结构树（书 → 卷 → 分段 → 章，含每卷埋下与回收的伏笔）。"""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Header
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncConnection

from .. import crud, db
from ..deps import conn, require_role, version_header, world_role
from ..errors import ApiError, bad_request, not_found

router = APIRouter(tags=["outline"])

VCOLS = ["id", "world_id", "book_id", "seq", "name", "chapters", "map_note", "realm_note", "enemy_note", "goal", "hook", "version", "deleted_at"]
VOL = crud.Resource("outline_volume", ["book_id", "seq", "name", "chapters", "map_note", "realm_note", "enemy_note", "goal", "hook"],
                    read_cols=VCOLS, label="卷", order_by="seq")
ACOLS = ["id", "world_id", "volume_id", "chapters", "name", "summary", "version", "deleted_at"]
ARC = crud.Resource("outline_arc", ["volume_id", "chapters", "name", "summary"], read_cols=ACOLS, label="分段", order_by="chapters, id")


class VolumeIn(BaseModel):
    book_id: uuid.UUID
    seq: int | None = None
    name: str = Field(min_length=1, max_length=200)
    chapters: list[int | None] | None = None      # 不填：自动接在上一卷后面，结束章开放（写到哪章算哪章）
    map_note: str | None = None
    realm_note: str | None = None
    enemy_note: str | None = None
    goal: str | None = None
    hook: str | None = None


class VolumePatch(BaseModel):
    seq: int | None = None
    name: str | None = Field(None, min_length=1, max_length=200)
    chapters: list[int | None] | None = None
    map_note: str | None = None
    realm_note: str | None = None
    enemy_note: str | None = None
    goal: str | None = None
    hook: str | None = None


class ArcIn(BaseModel):
    volume_id: uuid.UUID
    chapters: list[int | None]
    name: str = Field(min_length=1, max_length=200)
    summary: str | None = None


class ArcPatch(BaseModel):
    chapters: list[int | None] | None = None
    name: str | None = Field(None, min_length=1, max_length=200)
    summary: str | None = None


def _range(v: list[int | None]) -> tuple[int, int | None]:
    a, b = (list(v) + [None, None])[:2]
    if a is None:
        raise bad_request("章节区间必须有起点")
    if b is not None and a >= b:
        raise bad_request("区间 [from, to) 要求 from < to")
    return a, b


async def _check_overlap(c: AsyncConnection, book_id: uuid.UUID, rng: tuple, self_id: uuid.UUID | None) -> None:
    r = crud.range_text(list(rng))
    hit = await db.scalar(c, """SELECT name FROM outline_volume WHERE book_id = :b AND deleted_at IS NULL AND chapters && CAST(:r AS int4range)
                                   AND (CAST(:me AS uuid) IS NULL OR id <> :me) LIMIT 1""", b=book_id, r=r, me=self_id)
    if hit:
        raise ApiError(409, "overlap", f"章节区间与「{hit}」重叠")


async def _auto_range(c: AsyncConnection, book_id: uuid.UUID) -> tuple[int, int | None]:
    """新卷不填范围时：接在最后一卷后面。最后一卷如果还是开放的（结束章为空），在它最后一章之后收口。"""
    last = await db.one(c, """SELECT id, lower(chapters) AS a, upper(chapters) AS b FROM outline_volume
                              WHERE book_id = :b AND deleted_at IS NULL ORDER BY lower(chapters) DESC LIMIT 1""", b=book_id)
    if not last:
        first = await db.scalar(c, "SELECT min(no) FROM chapter WHERE book_id = :b AND deleted_at IS NULL", b=book_id)
        return (1 if first is None else min(first, 1)), None
    if last["b"] is not None:
        return last["b"], None
    top = await db.scalar(c, "SELECT max(no) FROM chapter WHERE book_id = :b AND deleted_at IS NULL AND no >= :a", b=book_id, a=last["a"])
    start = (top or last["a"]) + 1
    await db.execute(c, "UPDATE outline_volume SET chapters = int4range(:a, :s) WHERE id = :id", a=last["a"], s=start, id=last["id"])
    return start, None


# ---------------- 卷 ----------------
@router.get("/worlds/{w}/outline/volumes")
async def list_volumes(w: uuid.UUID, book: uuid.UUID | None = None, c: AsyncConnection = Depends(conn)):
    await world_role(c, w)
    return await crud.list_(c, VOL, w, ["(CAST(:b AS uuid) IS NULL OR book_id = :b)"], b=book)


@router.post("/worlds/{w}/outline/volumes")
async def create_volume(w: uuid.UUID, body: VolumeIn, c: AsyncConnection = Depends(conn)):
    await require_role(c, w, "editor")
    if not await db.scalar(c, "SELECT 1 FROM book WHERE id = :b AND world_id = :w AND deleted_at IS NULL", b=body.book_id, w=w):
        raise bad_request("书不存在")
    if body.chapters is None or body.chapters[:1] in ([], [None]):
        rng = await _auto_range(c, body.book_id)
    else:
        rng = _range(body.chapters)
    await _check_overlap(c, body.book_id, rng, None)
    d = body.model_dump()
    d["chapters"] = list(rng)
    if d["seq"] is None:
        d["seq"] = await db.scalar(c, "SELECT coalesce(max(seq), 0) + 1 FROM outline_volume WHERE book_id = :b AND deleted_at IS NULL", b=body.book_id)
    return await crud.create(c, VOL, w, d)


@router.put("/worlds/{w}/outline/volumes/{vid}")
async def update_volume(w: uuid.UUID, vid: uuid.UUID, body: VolumePatch, version: int = Depends(version_header),
                        c: AsyncConnection = Depends(conn)):
    await require_role(c, w, "editor")
    d = body.model_dump(exclude_unset=True)
    for k in ("name", "seq", "chapters"):
        if k in d and d[k] is None:
            d.pop(k)
    if "chapters" in d:
        cur = await crud.get(c, VOL, w, vid)
        rng = _range(d["chapters"])
        await _check_overlap(c, cur["book_id"], rng, vid)
        d["chapters"] = list(rng)
    return await crud.update(c, VOL, w, vid, version, d)


@router.delete("/worlds/{w}/outline/volumes/{vid}")
async def delete_volume(w: uuid.UUID, vid: uuid.UUID, if_match: str | None = Header(None), c: AsyncConnection = Depends(conn)):
    await require_role(c, w, "editor")
    await crud.soft_delete(c, VOL, w, vid, crud.if_match(if_match))
    await db.execute(c, "UPDATE outline_arc SET deleted_at = now() WHERE volume_id = :v AND deleted_at IS NULL", v=vid)
    return {"ok": True}


# ---------------- 分段 ----------------
@router.post("/worlds/{w}/outline/arcs")
async def create_arc(w: uuid.UUID, body: ArcIn, c: AsyncConnection = Depends(conn)):
    await require_role(c, w, "editor")
    await crud.get(c, VOL, w, body.volume_id)
    d = body.model_dump()
    d["chapters"] = list(_range(body.chapters))
    return await crud.create(c, ARC, w, d)


@router.put("/worlds/{w}/outline/arcs/{aid}")
async def update_arc(w: uuid.UUID, aid: uuid.UUID, body: ArcPatch, version: int = Depends(version_header),
                     c: AsyncConnection = Depends(conn)):
    await require_role(c, w, "editor")
    d = body.model_dump(exclude_unset=True)
    for k in ("name", "chapters"):
        if k in d and d[k] is None:
            d.pop(k)
    if "chapters" in d:
        d["chapters"] = list(_range(d["chapters"]))
    return await crud.update(c, ARC, w, aid, version, d)


@router.delete("/worlds/{w}/outline/arcs/{aid}")
async def delete_arc(w: uuid.UUID, aid: uuid.UUID, if_match: str | None = Header(None), c: AsyncConnection = Depends(conn)):
    await require_role(c, w, "editor")
    await crud.soft_delete(c, ARC, w, aid, crud.if_match(if_match))
    return {"ok": True}


# ---------------- 结构树 ----------------
def _in(rng: list | None, n: int | None) -> bool:
    if rng is None or n is None:
        return False
    return (rng[0] is None or n >= rng[0]) and (rng[1] is None or n < rng[1])


@router.get("/worlds/{w}/outline")
async def outline_tree(w: uuid.UUID, book: uuid.UUID | None = None, brief: bool = False, c: AsyncConnection = Depends(conn)):
    """书 → 卷 → 分段 → 章。每卷附带"埋下"（plant_chapter 落在本卷）与"回收"（payoff 节点或回收事件所在章落在本卷）的伏笔。
    brief=1：章只给章纲/钩子前 120 字预览（outline_preview / hook_preview），分段简介同理（summary_preview）；完整内容按需取。"""
    await world_role(c, w)
    books = await db.rows(c, """SELECT id, name, seq, summary, core, theme, main_line, sub_lines, writing_rules, version FROM book
                                 WHERE world_id = :w AND deleted_at IS NULL AND (CAST(:b AS uuid) IS NULL OR id = :b) ORDER BY seq, created_at""",
                          w=w, b=book)
    if book and not books:
        raise not_found("书")
    ids = crud.pg_array([b["id"] for b in books])
    vols = [crud.norm(v) for v in await db.rows(c, f"SELECT {', '.join(VCOLS)} FROM outline_volume WHERE world_id = :w AND deleted_at IS NULL "
                                                f"AND book_id = ANY(CAST(:ids AS uuid[])) ORDER BY book_id, seq", w=w, ids=ids)]
    acols = [x for x in ACOLS if x != "summary"] + ["left(summary, 120) AS summary_preview"] if brief else ACOLS
    arcs = [crud.norm(a) for a in await db.rows(c, f"SELECT {', '.join(acols)} FROM outline_arc WHERE world_id = :w AND deleted_at IS NULL ORDER BY chapters, id", w=w)]
    text_cols = ("left(outline, 120) AS outline_preview, char_length(outline) AS outline_len, left(hook, 120) AS hook_preview"
                 if brief else "outline, hook")
    chs = [crud.norm(x) for x in await db.rows(c, f"""SELECT id, book_id, volume, no, title, {text_cols}, word_count, target_words,
                                                           (body_cipher IS NOT NULL OR body_plain IS NOT NULL) AS has_body
                                                      FROM chapter WHERE world_id = :w AND deleted_at IS NULL AND book_id = ANY(CAST(:ids AS uuid[]))
                                                     ORDER BY book_id, no""", w=w, ids=ids)]
    fss = [crud.norm(x) for x in await db.rows(c, """
        SELECT f.id, f.title, f.status, f.importance, f.book_id, f.plant_chapter, f.due_chapter,
               (SELECT min(s.chapter_no) FROM foreshadow_step s WHERE s.foreshadow_id = f.id AND s.kind = 'payoff') AS payoff_chapter
          FROM foreshadow f WHERE f.world_id = :w AND f.deleted_at IS NULL AND f.book_id = ANY(CAST(:ids AS uuid[]))""", w=w, ids=ids)]
    out = []
    for b in books:
        bch = [x for x in chs if x["book_id"] == b["id"]]
        bfs = [x for x in fss if x["book_id"] == b["id"]]
        vnodes, covered = [], set()
        for v in [v for v in vols if v["book_id"] == b["id"]]:
            vch = [x for x in bch if _in(v["chapters"], x["no"])]
            covered.update(x["id"] for x in vch)
            anodes = [{**a, "chapter_ids": [x["id"] for x in vch if _in(a["chapters"], x["no"])]} for a in arcs if a["volume_id"] == v["id"]]
            vnodes.append({**v, "arcs": anodes, "chapters": vch, "range": v["chapters"],
                           "foreshadows_planted": [x for x in bfs if _in(v["chapters"], x["plant_chapter"])],
                           "foreshadows_paid": [x for x in bfs if _in(v["chapters"], x["payoff_chapter"])]})
        out.append({**crud.norm(b), "volumes": vnodes, "loose_chapters": [x for x in bch if x["id"] not in covered]})
    return out
