"""章节正文修订的保留与修剪（R28）。

规则：手动保存都留一版；自动保存只在内容变化且距上一版 ≥ 10 分钟时留一版；
保留最近 200 版，另外每天保留（当天最新的）一版，保留 1 年。
修剪函数 prune_chapter / prune_world / prune_all 供 ops 的定时任务调用（维护身份能看见全部世界）。
chapter_revision 的删除策略是 owner 才能删，所以请求路径里由 editor 触发的修剪不会生效，由定时任务兜底。
"""
from __future__ import annotations

import uuid

from sqlalchemy.ext.asyncio import AsyncConnection

from .. import db

AUTOSAVE_MIN_GAP_MINUTES = 10
KEEP_LATEST = 200
KEEP_DAILY_DAYS = 365

_KEEP = f"""
  SELECT version FROM (SELECT version FROM chapter_revision WHERE chapter_id = c.id ORDER BY version DESC LIMIT {KEEP_LATEST}) a
  UNION
  SELECT max(version) FROM chapter_revision WHERE chapter_id = c.id AND created_at > now() - interval '{KEEP_DAILY_DAYS} days'
   GROUP BY (created_at AT TIME ZONE 'UTC')::date
"""


async def should_keep(c: AsyncConnection, chapter_id: uuid.UUID, *, autosave: bool, changed: bool) -> bool:
    if not autosave:
        return True
    if not changed:
        return False
    last = await db.scalar(c, "SELECT max(created_at) FROM chapter_revision WHERE chapter_id = :c", c=chapter_id)
    if last is None:
        return True
    return bool(await db.scalar(c, "SELECT now() - :t >= make_interval(mins => :m)", t=last, m=AUTOSAVE_MIN_GAP_MINUTES))


async def next_version(c: AsyncConnection, chapter_id: uuid.UUID) -> int:
    return int(await db.scalar(c, "SELECT coalesce(max(version), 0) + 1 FROM chapter_revision WHERE chapter_id = :c", c=chapter_id))


async def prune_chapter(c: AsyncConnection, chapter_id: uuid.UUID) -> int:
    return await db.execute(c, f"""
        DELETE FROM chapter_revision r USING chapter c
         WHERE c.id = :c AND r.chapter_id = c.id
           AND r.version NOT IN ({_KEEP})""", c=chapter_id)


async def prune_world(c: AsyncConnection, world_id: uuid.UUID) -> int:
    return await db.execute(c, f"""
        DELETE FROM chapter_revision r USING chapter c
         WHERE c.world_id = :w AND r.chapter_id = c.id
           AND r.version NOT IN ({_KEEP})""", w=world_id)


async def prune_all(c: AsyncConnection) -> int:
    """全部世界（需要维护身份连接，如 novel_cron）。"""
    return await db.execute(c, f"""
        DELETE FROM chapter_revision r USING chapter c
         WHERE r.chapter_id = c.id AND r.version NOT IN ({_KEEP})""")
