"""叙事序（3.5）：(world_year, book.seq, chapter.no, event.seq)。world_year 为空时沿同一本书向前填充，仍为空取 0。"""
from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncConnection

from .. import db


@dataclass
class Chap:
    id: uuid.UUID
    book_id: uuid.UUID
    book_seq: int
    book_name: str
    no: int
    year: int | None          # 原始 world_year
    key: tuple                # 叙事序键


class Order:
    def __init__(self, chapters: list[Chap]):
        self.by_id = {c.id: c for c in chapters}
        self.by_pos = {(c.book_id, c.no): c for c in chapters}
        self._book = {}
        for c in chapters:
            self._book.setdefault(c.book_id, []).append(c)
        for v in self._book.values():
            v.sort(key=lambda c: c.no)
        self.book_seq = {c.book_id: c.book_seq for c in chapters}

    def chapter(self, chapter_id) -> Chap | None:
        return self.by_id.get(chapter_id)

    def key_at(self, book_id, no: int) -> tuple:
        """(书, 章号) 的叙事序键；章节不存在时用同书前一章的年份估算。"""
        c = self.by_pos.get((book_id, no))
        if c:
            return c.key
        year, seq = 0, self.book_seq.get(book_id, 0)
        for x in self._book.get(book_id, []):
            if x.no <= no:
                year = x.key[0]
        return (year, seq, no, 0)

    def year_at(self, book_id, no: int) -> int | None:
        c = self.by_pos.get((book_id, no))
        return c.year if c else None


async def load_order(c: AsyncConnection, world: uuid.UUID) -> Order:
    rs = await db.rows(c, """SELECT ch.id, ch.book_id, b.seq AS book_seq, b.name AS book_name, ch.no, ch.world_year
                               FROM chapter ch JOIN book b ON b.id = ch.book_id AND b.deleted_at IS NULL
                              WHERE ch.world_id = :w AND ch.deleted_at IS NULL ORDER BY b.seq, b.id, ch.no""", w=world)
    out, last = [], {}
    for r in rs:
        y = r["world_year"]
        if y is None:
            y = last.get(r["book_id"], 0)
        else:
            last[r["book_id"]] = y
        out.append(Chap(r["id"], r["book_id"], r["book_seq"], r["book_name"], r["no"], r["world_year"], (y, r["book_seq"], r["no"], 0)))
    return Order(out)
