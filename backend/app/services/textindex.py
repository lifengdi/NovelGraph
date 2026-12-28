"""jieba 分词（5.5）。词典 = 世界全部实体名与别名，每进程缓存，按 world.dict_rev 失效【T9】。

接口：tokenize(conn, world_id, text) -> list[str]。
指纹除了 dict_rev，还带实体数和最近更新时间：编辑者改名时不一定有权限 +1 dict_rev（world 只有 owner 能 UPDATE）。
"""
from __future__ import annotations

import re
import uuid

import jieba
from sqlalchemy.ext.asyncio import AsyncConnection

from .. import db

jieba.setLogLevel(60)
_cache: dict[uuid.UUID, tuple[tuple, "jieba.Tokenizer"]] = {}
_WORD = re.compile(r"\w", re.U)


async def _fingerprint(conn: AsyncConnection, world_id: uuid.UUID) -> tuple:
    r = await db.one(conn, """SELECT w.dict_rev, count(e.id) AS n, max(e.updated_at) AS mx
                                FROM world w LEFT JOIN entity e ON e.world_id = w.id AND e.deleted_at IS NULL
                               WHERE w.id = :w GROUP BY w.dict_rev""", w=world_id)
    return (r["dict_rev"], r["n"], r["mx"]) if r else (None,)


async def get_tokenizer(conn: AsyncConnection, world_id: uuid.UUID) -> "jieba.Tokenizer":
    fp = await _fingerprint(conn, world_id)
    hit = _cache.get(world_id)
    if hit and hit[0] == fp:
        return hit[1]
    tk = jieba.Tokenizer()
    rows = await db.rows(conn, "SELECT name, aliases FROM entity WHERE world_id = :w AND deleted_at IS NULL", w=world_id)
    for r in rows:
        for w in [r["name"], *(r["aliases"] or [])]:
            if w and len(w.strip()) >= 1:
                tk.add_word(w.strip(), freq=100000)
    _cache[world_id] = (fp, tk)
    return tk


async def tokenize(conn: AsyncConnection, world_id: uuid.UUID, text: str) -> list[str]:
    if not text:
        return []
    tk = await get_tokenizer(conn, world_id)
    return [t.strip().lower() for t in tk.cut_for_search(text) if t.strip() and _WORD.search(t)]


async def reindex_entity(conn: AsyncConnection, world_id: uuid.UUID, entity_id: uuid.UUID) -> None:
    """重算一个实体的 search_tsv，并让词典版本 +1（AI 建议写入实体后由 services/apply.py 调用）。"""
    from .. import db
    from ..routers.entities import TSV_SQL, tsv_params
    e = await db.one(conn, "SELECT name, aliases, summary, attrs FROM entity WHERE world_id = :w AND id = :id", w=world_id, id=entity_id)
    if not e:
        return
    p = await tsv_params(conn, world_id, e["name"], list(e["aliases"] or []), e["summary"], e["attrs"])
    await db.execute(conn, f"UPDATE entity SET search_tsv = {TSV_SQL} WHERE world_id = :w AND id = :id", w=world_id, id=entity_id, **p)
    await db.execute(conn, "SELECT bump_dict_rev(:w)", w=world_id)
