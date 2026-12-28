"""分析与运维模块测试的公共造数函数（直接以业务连接/超级用户写库）。"""
from __future__ import annotations

import uuid

import psycopg

from app import db
from app.services.textindex import tokenize
from conftest import DBN, HOST, SUPER


def su(sql: str, *args):
    """超级用户直连测试库执行一条 SQL（造回填时间的数据、改成员关系）；有结果就返回全部行。"""
    with psycopg.connect(f"postgresql://{SUPER}@{HOST}/{DBN}", autocommit=True) as c:
        cur = c.execute(sql, args or None)
        return cur.fetchall() if cur.description else None


async def uid(client) -> uuid.UUID:
    return uuid.UUID((await client.get("/auth/session")).json()["user"]["id"])


async def mkworld(client, name: str, encrypt: bool = True, preset: str = "xianxia") -> uuid.UUID:
    r = await client.post("/worlds", json={"name": name, "encrypt_body": encrypt, "preset": preset})
    assert r.status_code == 200, r.text
    return uuid.UUID(r.json()["id"])


class Seed:
    """以某个用户的业务连接往世界里写数据；每个方法一个事务。"""

    def __init__(self, user: uuid.UUID, world: uuid.UUID):
        self.u, self.w = user, world

    async def run(self, sql: str, **p):
        async with db.tx("app", self.u) as c:
            return await db.rows(c, sql, **p)

    async def entity(self, type_: str, name: str, attrs: dict | None = None, aliases: list[str] | None = None, summary: str | None = None,
                     tags: list[str] | None = None, index: bool = True) -> uuid.UUID:
        eid = uuid.uuid4()
        async with db.tx("app", self.u) as c:
            await db.execute(c, """INSERT INTO entity (id, world_id, type, name, aliases, summary, attrs, tags)
                                   VALUES (:id, :w, :t, :n, ARRAY(SELECT jsonb_array_elements_text(CAST(:al AS jsonb))), :s, CAST(:a AS jsonb),
                                           ARRAY(SELECT jsonb_array_elements_text(CAST(:tg AS jsonb))))""",
                             id=eid, w=self.w, t=type_, n=name, al=aliases or [], s=summary, a=attrs or {}, tg=tags or [])
            if index:       # 实体入库后再分词：词典里已经有它自己的名字
                tokens = " ".join(await tokenize(c, self.w, " ".join([name, *(aliases or []), summary or ""])))
                await db.execute(c, "UPDATE entity SET search_tsv = to_tsvector('simple', :tok) WHERE id = :id", tok=tokens, id=eid)
        return eid

    async def book(self, name: str, seq: int = 1) -> uuid.UUID:
        bid = uuid.uuid4()
        await self.run("INSERT INTO book (id, world_id, name, seq) VALUES (:id, :w, :n, :s)", id=bid, w=self.w, n=name, s=seq)
        return bid

    async def chapter(self, book: uuid.UUID, no: int, year: int | None = None, title: str | None = None, plain: str | None = None) -> uuid.UUID:
        cid = uuid.uuid4()
        async with db.tx("app", self.u) as c:
            tok = " ".join(await tokenize(c, self.w, " ".join(filter(None, [title, plain]))))
            await db.execute(c, """INSERT INTO chapter (id, world_id, book_id, no, title, world_year, body_plain, search_tsv)
                                   VALUES (:id, :w, :b, :n, :t, :y, :p, to_tsvector('simple', :tok))""",
                             id=cid, w=self.w, b=book, n=no, t=title or f"第{no}章", y=year, p=plain, tok=tok)
        return cid

    async def relation(self, src, dst, type_: str, book=None, chapters: str | None = None, years: str | None = None) -> uuid.UUID:
        rid = uuid.uuid4()
        await self.run("""INSERT INTO relation (id, world_id, book_id, src, dst, type, chapters, years)
                          VALUES (:id, :w, :b, :s, :d, :t, CAST(:c AS int4range), CAST(:y AS int4range))""",
                       id=rid, w=self.w, b=book, s=src, d=dst, t=type_, c=chapters, y=years)
        return rid

    async def state(self, entity, chapter, attrs: dict) -> None:
        await self.run("INSERT INTO entity_state (world_id, entity_id, chapter_id, attrs) VALUES (:w, :e, :c, CAST(:a AS jsonb))",
                       w=self.w, e=entity, c=chapter, a=attrs)

    async def event(self, chapter, title: str, roles: dict | list[tuple], seq: int = 0, summary: str | None = None) -> uuid.UUID:
        eid = uuid.uuid4()
        await self.run("INSERT INTO event (id, world_id, chapter_id, title, seq, summary) VALUES (:id, :w, :c, :t, :s, :sm)",
                       id=eid, w=self.w, c=chapter, t=title, s=seq, sm=summary)
        for ent, role in (roles.items() if isinstance(roles, dict) else roles):
            await self.run("INSERT INTO event_role (world_id, event_id, entity_id, role) VALUES (:w, :e, :p, :r)", w=self.w, e=eid, p=ent, r=role)
        return eid

    async def foreshadow(self, title: str, due: int, book=None) -> uuid.UUID:
        fid = uuid.uuid4()
        await self.run("INSERT INTO foreshadow (id, world_id, title, due_chapter, book_id) VALUES (:id, :w, :t, :d, :b)",
                       id=fid, w=self.w, t=title, d=due, b=book)
        return fid
