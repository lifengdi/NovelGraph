"""JSON 导入包里的书与大纲：总纲字段、卷、分段、章纲、伏笔、设定出场。

格式（JSON 全量包 books[] 的可选字段）：
  {"name": "书名", "summary", "core", "theme", "main_line", "sub_lines": [{"name","desc"}], "writing_rules": [],
   "volumes": [{"seq", "name", "chapters": [起, 止), "goal", "hook", "map_note", "realm_note", "enemy_note",
                "arcs": [{"name", "chapters": [起, 止), "summary"}]}],
   "chapters": [{"no", "volume", "title", "outline", "hook", "requirements": [], "target_words"}],
   "foreshadows": [{"title", "category", "importance", "description", "plant_note", "payoff_note", "tip",
                    "plant_chapter", "due_chapter", "status", "entities": [设定名], "steps": [{"chapter_no", "kind", "note"}]}],
   "appearances": [{"entity": 设定名, "chapters": [起, 止)}]}

幂等规则：书按名字匹配，没有就新建；书的总纲字段只填空着的；卷只在这本书还没有任何卷时写入；
章节号已存在就跳过；同名伏笔跳过；出场记录重复的不再写。
"""
from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncConnection

from .. import crud, db

BOOK_FIELDS = ("summary", "core", "theme", "main_line", "sub_lines", "writing_rules")


def has_outline(b: dict) -> bool:
    return any(b.get(k) for k in (*BOOK_FIELDS, "volumes", "chapters", "foreshadows", "appearances"))


def summarize(books: list[dict]) -> dict:
    s = {"books": 0, "volumes": 0, "arcs": 0, "chapters": 0, "foreshadows": 0, "appearances": 0}
    for b in books:
        if not has_outline(b):
            continue
        s["books"] += 1
        s["volumes"] += len(b.get("volumes") or [])
        s["arcs"] += sum(len(v.get("arcs") or []) for v in b.get("volumes") or [])
        s["chapters"] += len(b.get("chapters") or [])
        s["foreshadows"] += len(b.get("foreshadows") or [])
        s["appearances"] += len(b.get("appearances") or [])
    return s


def _rng(v: Any) -> tuple[int, int | None] | None:
    if not isinstance(v, (list, tuple)) or not v or v[0] is None:
        return None
    a = int(v[0])
    b = int(v[1]) if len(v) > 1 and v[1] is not None else None
    if b is not None and b <= a:
        return None
    return a, b


async def ensure_books(c: AsyncConnection, w: uuid.UUID, books: list[dict]) -> int:
    """在写关系之前先把包里的书建好，关系才能按书名对上。返回新建数。"""
    from ..routers.books import BOOK, _prep
    made = 0
    for b in books:
        name = (b.get("name") or "").strip()
        if not name or not has_outline(b):
            continue
        if await db.scalar(c, "SELECT 1 FROM book WHERE world_id = :w AND name = :n AND deleted_at IS NULL", w=w, n=name):
            continue
        seq = await db.scalar(c, "SELECT coalesce(max(seq), 0) + 1 FROM book WHERE world_id = :w AND deleted_at IS NULL", w=w)
        d = {"name": name, "seq": seq, **{k: b[k] for k in BOOK_FIELDS if b.get(k) is not None}}
        d.setdefault("sub_lines", [])
        d.setdefault("writing_rules", [])
        await crud.create(c, BOOK, w, _prep(d))
        made += 1
    return made


async def commit_books(c: AsyncConnection, w: uuid.UUID, books: list[dict], by_name: dict[str, Any], books_created: int = 0) -> dict:
    """先调用 ensure_books（关系写入前），再调用本函数写大纲。"""
    from ..routers.books import BOOK, _prep
    from ..routers.chapters import _tsv
    from ..routers.foreshadows import FS
    from ..routers.outline import ARC, VOL
    st = {"books_created": 0, "volumes": 0, "arcs": 0, "chapters": 0, "chapters_skipped": 0, "foreshadows": 0,
          "foreshadows_skipped": 0, "appearances": 0, "unresolved_entities": 0, "bodies": 0, "bodies_skipped": 0}
    plain_world: bool | None = None
    st["books_created"] = books_created + await ensure_books(c, w, books)
    for b in books:
        name = (b.get("name") or "").strip()
        if not name or not has_outline(b):
            continue
        cur = await db.one(c, f"SELECT {', '.join(['id', 'version', *BOOK_FIELDS])} FROM book WHERE world_id = :w AND name = :n "
                              "AND deleted_at IS NULL ORDER BY seq LIMIT 1", w=w, n=name)
        bid = cur["id"]
        fill = {k: b[k] for k in BOOK_FIELDS if b.get(k) and not cur[k]}
        if fill:
            await crud.update(c, BOOK, w, bid, None, _prep(fill))

        # 卷与分段：这本书还没有卷时才写
        vols = b.get("volumes") or []
        if vols and not await db.scalar(c, "SELECT 1 FROM outline_volume WHERE book_id = :b AND deleted_at IS NULL", b=bid):
            for i, v in enumerate(sorted(vols, key=lambda x: x.get("seq") or 0), 1):
                r = _rng(v.get("chapters"))
                if r is None:
                    continue
                vrow = await crud.create(c, VOL, w, {"book_id": bid, "seq": v.get("seq") or i, "name": v.get("name") or f"第{i}卷",
                                                     "chapters": list(r), **{k: v.get(k) for k in
                                                                             ("goal", "hook", "map_note", "realm_note", "enemy_note")}})
                st["volumes"] += 1
                for a in v.get("arcs") or []:
                    ar = _rng(a.get("chapters"))
                    if ar is None or not a.get("name"):
                        continue
                    await crud.create(c, ARC, w, {"volume_id": vrow["id"], "chapters": list(ar), "name": a["name"],
                                                  "summary": a.get("summary")})
                    st["arcs"] += 1

        # 章纲：章节号已存在就跳过
        have = {r["no"] for r in await db.rows(c, "SELECT no FROM chapter WHERE book_id = :b AND deleted_at IS NULL", b=bid)}
        for ch in sorted(b.get("chapters") or [], key=lambda x: x.get("no") or 0):
            no = ch.get("no")
            if not isinstance(no, int) or no < 1:
                continue
            if no in have:
                st["chapters_skipped"] += 1
                continue
            # 正文：只有不加密的世界能由服务端写入；加密世界的正文必须在浏览器里加密后上传，这里跳过
            body = ch.get("body") if isinstance(ch.get("body"), str) and ch.get("body").strip() else None
            if body is not None and plain_world is None:
                plain_world = not await db.scalar(c, "SELECT encrypt_body OR decryption IS NOT NULL FROM world WHERE id = :w", w=w)
            if body is not None and not plain_world:
                st["bodies_skipped"] += 1
                body = None
            tsv = await _tsv(c, w, ch.get("title"), ch.get("outline"), body)
            cid = uuid.uuid4()
            await db.execute(c, """INSERT INTO chapter (id, world_id, book_id, no, volume, title, outline, hook, requirements, target_words,
                                                        body_plain, body_rev, word_count, search_tsv)
                                   VALUES (:id, :w, :b, :no, :v, :t, :o, :h, CAST(:req AS text[]), :tw, :bp, :br, :wc, to_tsvector('simple', :tsv))""",
                             id=cid, w=w, b=bid, no=no, v=ch.get("volume"), t=ch.get("title"), o=ch.get("outline"),
                             h=ch.get("hook"), req=crud.pg_array(ch.get("requirements") or []), tw=ch.get("target_words"),
                             bp=body, br=1 if body else 0, wc=len("".join(body.split())) if body else 0, tsv=tsv)
            if body:
                await db.execute(c, "INSERT INTO chapter_revision (world_id, chapter_id, version, body_plain) VALUES (:w, :c, 1, :p)",
                                 w=w, c=cid, p=body)
                st["bodies"] += 1
            have.add(no)
            st["chapters"] += 1

        # 伏笔：同一本书里同名的跳过
        titles = {r["title"] for r in await db.rows(c, "SELECT title FROM foreshadow WHERE world_id = :w AND book_id = :b AND deleted_at IS NULL",
                                                     w=w, b=bid)}
        for f in b.get("foreshadows") or []:
            t = (f.get("title") or "").strip()
            if not t:
                continue
            if t in titles:
                st["foreshadows_skipped"] += 1
                continue
            imp = f.get("importance") if f.get("importance") in ("一般", "重要", "核心") else None
            status = f.get("status") if f.get("status") in ("open", "paid", "dropped") else "open"
            row = await crud.create(c, FS, w, {"title": t, "category": f.get("category"), "importance": imp,
                                               "description": f.get("description"), "plant_note": f.get("plant_note"),
                                               "payoff_note": f.get("payoff_note"), "tip": f.get("tip"), "book_id": bid,
                                               "plant_chapter": f.get("plant_chapter"), "due_chapter": f.get("due_chapter"),
                                               "status": status})
            titles.add(t)
            st["foreshadows"] += 1
            for en in dict.fromkeys(f.get("entities") or []):
                eid = by_name.get(en)
                if eid is None:
                    st["unresolved_entities"] += 1
                    continue
                await db.execute(c, """INSERT INTO foreshadow_entity (world_id, foreshadow_id, entity_id) VALUES (:w, :f, :e)
                                       ON CONFLICT (foreshadow_id, entity_id) DO NOTHING""", w=w, f=row["id"], e=eid)
            for s in f.get("steps") or []:
                if s.get("kind") not in ("plant", "reinforce", "payoff") or not isinstance(s.get("chapter_no"), int) or s["chapter_no"] < 1:
                    continue
                await db.execute(c, """INSERT INTO foreshadow_step (id, world_id, foreshadow_id, chapter_no, kind, note)
                                       VALUES (:id, :w, :f, :n, :k, :t)""",
                                 id=uuid.uuid4(), w=w, f=row["id"], n=s["chapter_no"], k=s["kind"], t=s.get("note"))

        # 设定出场
        for ap in b.get("appearances") or []:
            eid = by_name.get(ap.get("entity"))
            r = _rng(ap.get("chapters"))
            if eid is None or r is None:
                st["unresolved_entities"] += 1
                continue
            n = await db.execute(c, """INSERT INTO appearance (world_id, entity_id, book_id, chapters, role_note)
                                       VALUES (:w, :e, :b, CAST(:r AS int4range), :note)
                                       ON CONFLICT (entity_id, book_id, chapters) DO UPDATE SET deleted_at = NULL
                                       WHERE appearance.deleted_at IS NOT NULL""",
                                 w=w, e=eid, b=bid, r=crud.range_text(list(r)), note=ap.get("role_note"))
            st["appearances"] += 1 if n else 0
    return st
