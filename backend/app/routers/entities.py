"""实体：CRUD、筛选、详情聚合（含时间切片）、软删除与恢复（3.2、3.5、5.5）。"""
from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, Header, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncConnection

from .. import crud, db
from ..deps import conn, require_role, version_header, world_role
from ..errors import ApiError, bad_request, conflict, not_found
from ..services import textindex
from . import schemas as sch

router = APIRouter(tags=["entities"])

COLS = ["id", "world_id", "type", "name", "aliases", "summary", "attrs", "tags", "profile", "secret",
        "version", "created_at", "updated_at", "deleted_at"]
ENTITY = crud.Resource("entity", ["type", "name", "aliases", "summary", "attrs", "tags", "profile", "secret"], read_cols=COLS,
                       label="设定", casts={"aliases": "text[]", "tags": "text[]"})
SEL = ", ".join(COLS)


# ---- 全文索引（5.5）：名字和别名 A、摘要 B、属性值 C；分词器见 services/textindex.py（按世界词典分词）----
def _attr_text(attrs: dict | None) -> str:
    parts: list[str] = []
    for val in (attrs or {}).values():
        if isinstance(val, (list, tuple)):
            parts.extend(str(x) for x in val if x is not None)
        elif isinstance(val, (str, int, float)) and not isinstance(val, bool):
            parts.append(str(val))
    return " ".join(parts)


async def tsv_params(c: AsyncConnection, w: uuid.UUID, name: str, aliases: list[str], summary: str | None, attrs: dict | None) -> dict:
    names = [name, *aliases]
    # 名字和别名整词一定进索引（新名字还不在进程词典里时，分词器可能把它拆开，整词保证查得到）
    a = [*await textindex.tokenize(c, w, " ".join(names)), *(x.strip().lower() for x in names if x.strip())]
    return {"t_a": " ".join(a), "t_b": " ".join(await textindex.tokenize(c, w, summary or "")),
            "t_c": " ".join(await textindex.tokenize(c, w, _attr_text(attrs)))}


TSV_SQL = ("setweight(to_tsvector('simple', :t_a), 'A') || setweight(to_tsvector('simple', :t_b), 'B') "
           "|| setweight(to_tsvector('simple', :t_c), 'C')")


async def bump_dict_rev(c: AsyncConnection, w: uuid.UUID) -> None:
    """名字或别名变化：同一事务里 world.dict_rev + 1（5.5）。world 的 UPDATE 策略只允许 owner，
    editor 执行时被 RLS 过滤成 0 行（不报错）；textindex 的缓存指纹带实体数和最近修改时间，editor 的改动同样会让词典重建。
    shortcut: 要让 editor 也 +1，需要一个 SECURITY DEFINER 的 bump_dict_rev(uuid) 迁移（见交付报告）。"""
    await db.execute(c, "SELECT bump_dict_rev(:w)", w=w)      # 009：editor 也能 +1


class EntityIn(BaseModel):
    type: str = Field(min_length=1, max_length=40)
    name: str = Field(min_length=1, max_length=200)
    aliases: list[str] = []
    summary: str | None = None
    attrs: dict[str, Any] = {}
    tags: list[str] = []
    profile: dict[str, Any] = {}
    secret: str | None = None


class EntityPatch(BaseModel):
    type: str | None = Field(None, min_length=1, max_length=40)
    name: str | None = Field(None, min_length=1, max_length=200)
    aliases: list[str] | None = None
    summary: str | None = None
    attrs: dict[str, Any] | None = None
    tags: list[str] | None = None
    profile: dict[str, Any] | None = None
    secret: str | None = None


def _dedupe(xs: list[str]) -> list[str]:
    out: list[str] = []
    for x in xs:
        x = x.strip()
        if x and x not in out:
            out.append(x)
    return out


async def _validate(c: AsyncConnection, w: uuid.UUID, type_: str, attrs: dict) -> None:
    fields = await sch.resolve_fields(c, w, type_)
    if fields is None:
        raise bad_request(f"未知的设定类型：{type_}")
    errs = sch.validate_attrs(fields, attrs)
    if errs:
        raise bad_request("属性不符合设定类型的定义", errors=errs)


async def create_entity(c: AsyncConnection, w: uuid.UUID, data: dict, *, validate: bool = True, id_: uuid.UUID | None = None) -> dict:
    data = dict(data)
    data["aliases"] = _dedupe(data.get("aliases") or [])
    data["tags"] = _dedupe(data.get("tags") or [])
    data.setdefault("attrs", {})
    data.setdefault("profile", {})
    if validate:
        await _validate(c, w, data["type"], data["attrs"])
    tsv = await tsv_params(c, w, data["name"], data["aliases"], data.get("summary"), data["attrs"])
    row = await db.one(c, f"""
        INSERT INTO entity (id, world_id, type, name, aliases, summary, attrs, tags, profile, secret, search_tsv)
        VALUES (:id, :w, :type, :name, CAST(:aliases AS text[]), :summary, CAST(:attrs AS jsonb), CAST(:tags AS text[]),
                CAST(:profile AS jsonb), :secret, {TSV_SQL})
        RETURNING {SEL}""", id=id_ or uuid.uuid4(), w=w, type=data["type"], name=data["name"], aliases=crud.pg_array(data["aliases"]),
                       summary=data.get("summary"), attrs=data["attrs"], tags=crud.pg_array(data["tags"]), profile=data["profile"],
                       secret=data.get("secret"), **tsv)
    await bump_dict_rev(c, w)
    return crud.norm(row)


async def update_entity(c: AsyncConnection, w: uuid.UUID, id_: uuid.UUID, version: int | None, patch: dict, *,
                        validate: bool = True) -> dict:
    cur = await db.one(c, f"SELECT {SEL} FROM entity WHERE world_id = :w AND id = :id AND deleted_at IS NULL", w=w, id=id_)
    if not cur:
        raise not_found("设定")
    if version is not None and cur["version"] != version:
        raise conflict(crud.norm(cur))
    m = {k: patch[k] for k in ("type", "name", "aliases", "summary", "attrs", "tags", "profile", "secret") if k in patch}
    if not m:
        return crud.norm(cur)
    new = {**cur, **m}
    new["aliases"] = _dedupe(new["aliases"] or [])
    new["tags"] = _dedupe(new["tags"] or [])
    if validate and ("attrs" in m or "type" in m):
        await _validate(c, w, new["type"], new["attrs"] or {})
    names_changed = new["name"] != cur["name"] or new["aliases"] != list(cur["aliases"] or [])
    tsv = await tsv_params(c, w, new["name"], new["aliases"], new["summary"], new["attrs"])
    row = await db.one(c, f"""
        UPDATE entity SET type = :type, name = :name, aliases = CAST(:aliases AS text[]), summary = :summary,
               attrs = CAST(:attrs AS jsonb), tags = CAST(:tags AS text[]), profile = CAST(:profile AS jsonb), secret = :secret,
               search_tsv = {TSV_SQL}
         WHERE world_id = :w AND id = :id AND deleted_at IS NULL AND (CAST(:v AS int) IS NULL OR version = :v)
        RETURNING {SEL}""", w=w, id=id_, v=version, type=new["type"], name=new["name"], aliases=crud.pg_array(new["aliases"]),
                       summary=new["summary"], attrs=new["attrs"] or {}, tags=crud.pg_array(new["tags"]), profile=new["profile"] or {},
                       secret=new["secret"], **tsv)
    if not row:
        raise conflict(crud.norm(await db.one(c, f"SELECT {SEL} FROM entity WHERE id = :id", id=id_)))
    if names_changed:
        await bump_dict_rev(c, w)
    return crud.norm(row)


def _opt_version(if_match: str | None) -> int | None:
    return crud.if_match(if_match)


# ---------------- 列表 ----------------
@router.get("/worlds/{w}/entities")
async def list_entities(w: uuid.UUID, type: str | None = None, tag: str | None = None, book: uuid.UUID | None = None,
                        q: str | None = None, limit: int = Query(50, ge=1, le=500), after: uuid.UUID | None = None,
                        fields: str = Query("full", pattern="^(full|brief)$"), c: AsyncConnection = Depends(conn)):
    """fields=brief：不返回 profile（长篇小传）、secret、attrs，简介只给前 120 字（summary 仍是原字段名，因为列表不会回写）。"""
    await world_role(c, w)
    where, p = ["e.world_id = :w", "e.deleted_at IS NULL"], {"w": w, "lim": limit}
    if type:
        where.append("e.type = :type")
        p["type"] = type
    if tag:
        where.append("CAST(:tag AS text) = ANY(e.tags)")
        p["tag"] = tag
    if book:
        where.append("EXISTS (SELECT 1 FROM appearance a WHERE a.entity_id = e.id AND a.book_id = :book AND a.deleted_at IS NULL)")
        p["book"] = book
    if q and q.strip():
        toks = " ".join(await textindex.tokenize(c, w, q))
        where.append("""(e.name ILIKE :like ESCAPE '\\' OR array_to_string(e.aliases, ' ') ILIKE :like ESCAPE '\\'
                         OR e.summary ILIKE :like ESCAPE '\\' OR e.search_tsv @@ websearch_to_tsquery('simple', :toks))""")
        p["like"] = f"%{crud.like_escape(q.strip())}%"
        p["toks"] = toks
    if after:
        where.append("(e.created_at, e.id) > (SELECT created_at, id FROM entity WHERE id = :after AND world_id = :w)")
        p["after"] = after
    cols = (["e.id", "e.world_id", "e.type", "e.name", "e.aliases", "left(e.summary, 120) AS summary", "e.tags", "e.version",
             "e.created_at", "e.updated_at"] if fields == "brief" else ['e.' + x for x in COLS])
    rs = await db.rows(c, f"SELECT {', '.join(cols)} FROM entity e WHERE {' AND '.join(where)} "
                          f"ORDER BY e.created_at, e.id LIMIT :lim", **p)
    return [crud.norm(r) for r in rs]


@router.get("/worlds/{w}/entities/counts")
async def entity_counts(w: uuid.UUID, c: AsyncConnection = Depends(conn)):
    await world_role(c, w)
    return {r["type"]: r["n"] for r in await db.rows(
        c, "SELECT type, count(*) AS n FROM entity WHERE world_id = :w AND deleted_at IS NULL GROUP BY type", w=w)}


@router.post("/worlds/{w}/entities")
async def post_entity(w: uuid.UUID, body: EntityIn, c: AsyncConnection = Depends(conn)):
    await require_role(c, w, "editor")
    return await create_entity(c, w, body.model_dump())


# ---------------- 详情聚合 ----------------
async def _point(c: AsyncConnection, w: uuid.UUID, book: uuid.UUID | None, chapter: int | None) -> dict | None:
    if not book:
        return None
    b = await db.one(c, "SELECT id, seq FROM book WHERE id = :b AND world_id = :w AND deleted_at IS NULL", b=book, w=w)
    if not b:
        raise not_found("书")
    year = None
    if chapter is not None:
        year = await db.scalar(c, "SELECT world_year FROM chapter WHERE book_id = :b AND no = :n AND deleted_at IS NULL", b=book, n=chapter)
    return {"book": book, "bseq": b["seq"], "n": chapter, "year": year}


# 叙事序 (world_year, book.seq, chapter.no)；章节没填世界历时与切片点同年，不影响先后（3.5）
_KEY = "(coalesce(ch.world_year, :y), b.seq, ch.no)"


@router.get("/worlds/{w}/entities/{eid}")
async def entity_detail(w: uuid.UUID, eid: uuid.UUID, book: uuid.UUID | None = None, chapter: int | None = None,
                        c: AsyncConnection = Depends(conn)):
    await world_role(c, w)
    ent = await db.one(c, f"SELECT {SEL} FROM entity WHERE world_id = :w AND id = :id", w=w, id=eid)
    if not ent or ent["deleted_at"]:
        raise not_found("设定")
    pt = await _point(c, w, book, chapter if book else None)
    sliced = bool(pt and pt["n"] is not None)
    lim = " AND " + _KEY + " <= (:y, :bseq, :n)" if sliced else ""
    sp = {"y": (pt["year"] or 0) if pt else 0, "bseq": pt["bseq"] if pt else 0, "n": pt["n"] if sliced else 0}

    fields = await sch.resolve_fields(c, w, ent["type"]) or []
    states = await db.rows(c, f"""
        SELECT es.chapter_id, es.attrs, es.note, ch.no AS chapter_no, ch.title AS chapter_title, ch.world_year, b.id AS book_id,
               b.name AS book_name, b.seq AS book_seq, ({_KEY} <= (:y, :bseq, :n)) AS in_slice
          FROM entity_state es JOIN chapter ch ON ch.id = es.chapter_id AND ch.deleted_at IS NULL
          JOIN book b ON b.id = ch.book_id AND b.deleted_at IS NULL
         WHERE es.entity_id = :e AND es.world_id = :w AND es.deleted_at IS NULL
         ORDER BY {_KEY}""", e=eid, w=w, **sp)
    cur_state: dict = {}
    last = None
    for s in states:
        if not sliced or s["in_slice"]:
            cur_state.update(s["attrs"] or {})
            last = s
    events = await db.rows(c, f"""
        SELECT ev.id, ev.title, ev.summary, ev.seq, er.role, ch.id AS chapter_id, ch.no AS chapter_no, ch.title AS chapter_title,
               b.id AS book_id, b.name AS book_name
          FROM event_role er JOIN event ev ON ev.id = er.event_id AND ev.deleted_at IS NULL
          JOIN chapter ch ON ch.id = ev.chapter_id AND ch.deleted_at IS NULL
          JOIN book b ON b.id = ch.book_id AND b.deleted_at IS NULL
         WHERE er.entity_id = :e AND er.world_id = :w AND er.deleted_at IS NULL{lim}
         ORDER BY {_KEY}, ev.seq""", e=eid, w=w, **sp)
    rel_where, rp = "", {"e": eid, "w": w}
    if pt:
        rel_where = " AND ((r.book_id = :rb AND (CAST(:rn AS int) IS NULL OR r.chapters IS NULL OR r.chapters @> CAST(:rn AS int)))" \
                    " OR (r.book_id IS NULL AND (r.years IS NULL OR CAST(:ry AS int) IS NULL OR r.years @> CAST(:ry AS int))))"
        rp.update(rb=pt["book"], rn=pt["n"], ry=pt["year"])
    rels = await db.rows(c, f"""
        SELECT r.id, r.type, r.book_id, r.chapters, r.years, r.attrs, r.version,
               CASE WHEN r.src = :e THEN 'out' ELSE 'in' END AS direction,
               o.id AS other_id, o.name AS other_name, o.type AS other_type
          FROM relation r JOIN entity o ON o.id = CASE WHEN r.src = :e THEN r.dst ELSE r.src END AND o.deleted_at IS NULL
         WHERE r.world_id = :w AND r.deleted_at IS NULL AND (r.src = :e OR r.dst = :e){rel_where}
         ORDER BY r.type, o.name""", **rp)
    apps = await db.rows(c, """
        SELECT a.book_id, b.name AS book_name, a.chapters, a.role_note FROM appearance a JOIN book b ON b.id = a.book_id
         WHERE a.entity_id = :e AND a.world_id = :w AND a.deleted_at IS NULL ORDER BY b.seq, a.chapters""", e=eid, w=w)
    return {
        "entity": crud.norm(ent), "fields": fields, "slice": pt and {"book": str(pt["book"]), "chapter": pt["n"], "world_year": pt["year"]},
        "state": cur_state, "state_at": last and {"chapter_id": last["chapter_id"], "chapter_no": last["chapter_no"], "book_id": last["book_id"]},
        "states": [crud.norm(s) for s in states], "events": [crud.norm(e) for e in events],
        "relations": [crud.norm(r) for r in rels], "appearances": [crud.norm(a) for a in apps],
    }


# ---------------- 修改、删除、恢复 ----------------
@router.get("/worlds/{w}/entities/{eid}/raw")
async def get_entity(w: uuid.UUID, eid: uuid.UUID, c: AsyncConnection = Depends(conn)):
    await world_role(c, w)
    return await crud.get(c, ENTITY, w, eid)


@router.put("/worlds/{w}/entities/{eid}")
async def put_entity(w: uuid.UUID, eid: uuid.UUID, body: EntityPatch, version: int = Depends(version_header),
                     c: AsyncConnection = Depends(conn)):
    await require_role(c, w, "editor")
    return await update_entity(c, w, eid, version, body.model_dump(exclude_unset=True))


@router.delete("/worlds/{w}/entities/{eid}")
async def delete_entity(w: uuid.UUID, eid: uuid.UUID, if_match: str | None = Header(None), c: AsyncConnection = Depends(conn)):
    await require_role(c, w, "editor")
    await crud.soft_delete(c, ENTITY, w, eid, _opt_version(if_match))
    await bump_dict_rev(c, w)
    return {"ok": True}


@router.post("/worlds/{w}/entities/{eid}/restore")
async def restore_entity(w: uuid.UUID, eid: uuid.UUID, c: AsyncConnection = Depends(conn)):
    await require_role(c, w, "editor")
    row = await crud.restore(c, ENTITY, w, eid)
    await bump_dict_rev(c, w)
    return row
