"""数据库连接。

- 业务连接池（novel_app）：每个请求一个事务，事务开头 `set_config('app.user_id', uid, true)`【R31】，RLS 依赖它。
- 鉴权连接池（novel_auth）：账号、会话、设备令牌、私钥密文。
- 定时任务连接（novel_cron）：只由 ops/ 下的定时任务使用；Web 进程不用（第 7 轮 G7）。
- 只读维护连接（novel_backup，kind='backup'）：/metrics 等跨世界只读汇总。
所有 SQL 都用 SQLAlchemy Core 的 text()，不用 ORM：表结构、触发器、RLS 都在数据库里，应用层只做薄封装。
"""
from __future__ import annotations

import json
import uuid
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine

from .config import get_settings

_engines: dict[str, AsyncEngine] = {}


def _engine(kind: str) -> AsyncEngine:
    if kind not in _engines:
        s = get_settings()
        url = {"app": s.database_url, "auth": s.auth_database_url, "cron": s.cron_database_url,
               "backup": s.backup_database_url.replace("postgresql://", "postgresql+psycopg://", 1)}[kind]
        # PgBouncer 事务模式下关闭服务端预编译【R31】
        _engines[kind] = create_async_engine(
            url, pool_size=10, max_overflow=10, pool_pre_ping=True,
            connect_args={"prepare_threshold": None},
        )
    return _engines[kind]


async def dispose_all() -> None:
    for e in _engines.values():
        await e.dispose()
    _engines.clear()


@asynccontextmanager
async def tx(kind: str = "app", user_id: uuid.UUID | str | None = None,
             extra: dict[str, str] | None = None) -> AsyncIterator[AsyncConnection]:
    """开一个事务；user_id 为空时不设置（业务连接上 app_uid() 会报错，即失败关闭）。"""
    async with _engine(kind).begin() as conn:
        if user_id is not None:
            await conn.execute(text("SELECT set_config('app.user_id', :u, true)"), {"u": str(user_id)})
        for k, v in (extra or {}).items():
            await conn.execute(text("SELECT set_config(:k, :v, true)"), {"k": k, "v": v})
        yield conn


def _conv(v: Any) -> Any:
    if isinstance(v, (dict, list)):
        return json.dumps(v, ensure_ascii=False)
    return v


async def rows(conn: AsyncConnection, sql: str, **params: Any) -> list[dict[str, Any]]:
    res = await conn.execute(text(sql), {k: _conv(v) for k, v in params.items()})
    if not res.returns_rows:
        return []
    return [dict(r._mapping) for r in res]


async def one(conn: AsyncConnection, sql: str, **params: Any) -> dict[str, Any] | None:
    r = await rows(conn, sql, **params)
    return r[0] if r else None


async def scalar(conn: AsyncConnection, sql: str, **params: Any) -> Any:
    res = await conn.execute(text(sql), {k: _conv(v) for k, v in params.items()})
    return res.scalar()


async def execute(conn: AsyncConnection, sql: str, **params: Any) -> int:
    res = await conn.execute(text(sql), {k: _conv(v) for k, v in params.items()})
    return res.rowcount
