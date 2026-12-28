"""系统设置的运行时读取（16.2）：带 60 秒进程内缓存。

Web 进程用鉴权连接读；ops 定时任务传 kind="cron"。管理员保存设置后调用 invalidate() 让本进程立刻生效，
其他进程最多 60 秒后生效。
"""
from __future__ import annotations

import time
from typing import Any

from . import db

TTL = 60.0
_cache: dict[tuple[str, str], tuple[float, Any]] = {}
_MISSING = object()


def invalidate() -> None:
    _cache.clear()


async def get(key: str, default: Any = None, kind: str = "auth") -> Any:
    now = time.monotonic()
    hit = _cache.get((kind, key))
    if hit and hit[0] > now:
        v = hit[1]
    else:
        async with db.tx(kind) as c:
            r = await db.one(c, "SELECT value FROM system_setting WHERE key = :k", k=key)
        v = r["value"] if r else _MISSING
        _cache[(kind, key)] = (now + TTL, v)
    return default if v is _MISSING or v is None else v
