"""业务表通用增删改查。

- 写操作走乐观锁：`UPDATE … WHERE id = :id AND version = :v AND deleted_at IS NULL`，影响 0 行返回 409 并附当前数据（5.2）。
  version、updated_at 由数据库触发器 bump_version() 维护，应用层不手动 +1【R30】。
- 删除是软删除；回收站可以恢复。
- 列名一律来自代码里的白名单，不接受客户端传入的列名。
"""
from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from typing import Any, Iterable

from sqlalchemy.ext.asyncio import AsyncConnection

from . import db
from .errors import conflict, not_found

JSON_COLS = {"attrs", "profile", "coords", "style", "label_pos", "params", "body", "sub_lines", "settings", "calendar",
             "target", "evidence", "base_versions", "payload", "config"}
RANGE_COLS = {"chapters", "years"}


@dataclass
class Resource:
    table: str
    cols: list[str]                       # 可写列
    read_cols: list[str] | None = None    # 读取的列（默认 *）
    label: str = "对象"
    has_version: bool = True
    soft_delete: bool = True
    order_by: str = "created_at"
    casts: dict[str, str] = field(default_factory=dict)   # 列 → SQL 类型

    def select(self) -> str:
        return ", ".join(self.read_cols) if self.read_cols else "*"


def _cast(r: Resource, col: str) -> str:
    if col in r.casts:
        return f"CAST(:{col} AS {r.casts[col]})"
    if col in JSON_COLS:
        return f"CAST(:{col} AS jsonb)"
    if col in RANGE_COLS:
        return f"CAST(:{col} AS int4range)"
    return f":{col}"


def range_text(v: Any) -> str | None:
    """[a, b) 列表或 {"from":a,"to":b} → int4range 文本；None 表示不限。"""
    if v is None or v == "":
        return None
    if isinstance(v, str):
        return v
    if isinstance(v, (list, tuple)):
        a, b = (list(v) + [None, None])[:2]
    else:
        a, b = v.get("from"), v.get("to")
    return f"[{'' if a is None else int(a)},{'' if b is None else int(b)})"


def norm(row: dict[str, Any] | None) -> dict[str, Any] | None:
    """把 int4range、bytes 转成前端好用的形式。"""
    if row is None:
        return None
    out = {}
    for k, v in row.items():
        if hasattr(v, "lower") and hasattr(v, "upper") and hasattr(v, "isempty"):
            out[k] = None if v.isempty else [v.lower, v.upper]
        elif isinstance(v, (bytes, memoryview)):
            import base64
            out[k] = base64.b64encode(bytes(v)).decode()
        else:
            out[k] = v
    return out


def _vals(r: Resource, data: dict[str, Any]) -> dict[str, Any]:
    out = {}
    for c in r.cols:
        if c in data:
            v = data[c]
            if c in RANGE_COLS:
                v = range_text(v)
            elif c in JSON_COLS and v is not None and not isinstance(v, str):
                v = json.dumps(v, ensure_ascii=False)
            out[c] = v
    return out


async def get(c: AsyncConnection, r: Resource, world: uuid.UUID, id_: Any, *, include_deleted: bool = False) -> dict:
    cond = "" if include_deleted or not r.soft_delete else " AND deleted_at IS NULL"
    row = await db.one(c, f"SELECT {r.select()} FROM {r.table} WHERE world_id = :w AND id = :id{cond}", w=world, id=id_)
    if not row:
        raise not_found(r.label)
    return norm(row)


async def list_(c: AsyncConnection, r: Resource, world: uuid.UUID, where: Iterable[str] = (), limit: int = 500,
                **params: Any) -> list[dict]:
    conds = ["world_id = :w"] + (["deleted_at IS NULL"] if r.soft_delete else []) + list(where)
    rs = await db.rows(c, f"SELECT {r.select()} FROM {r.table} WHERE {' AND '.join(conds)} ORDER BY {r.order_by} LIMIT :lim",
                       w=world, lim=min(limit, 5000), **params)
    return [norm(x) for x in rs]


async def create(c: AsyncConnection, r: Resource, world: uuid.UUID, data: dict[str, Any], id_: Any = None) -> dict:
    vals = _vals(r, data)
    vals["id"] = id_ or data.get("id") or uuid.uuid4()
    vals["world_id"] = world
    cols = list(vals)
    exprs = [(_cast(r, k) if k not in ("id", "world_id") else f":{k}") for k in cols]
    row = await db.one(c, f"INSERT INTO {r.table} ({', '.join(cols)}) VALUES ({', '.join(exprs)}) RETURNING {r.select()}", **vals)
    return norm(row)


async def update(c: AsyncConnection, r: Resource, world: uuid.UUID, id_: Any, version: int | None,
                 data: dict[str, Any]) -> dict:
    vals = _vals(r, data)
    if not vals:
        return await get(c, r, world, id_)
    sets = ", ".join(f"{k} = {_cast(r, k)}" for k in vals)
    cond = " AND deleted_at IS NULL" if r.soft_delete else ""
    vcond = " AND version = :_v" if r.has_version and version is not None else ""
    row = await db.one(c, f"UPDATE {r.table} SET {sets} WHERE world_id = :_w AND id = :_id{cond}{vcond} RETURNING {r.select()}",
                       _w=world, _id=id_, _v=version, **vals)
    if not row:
        cur = await db.one(c, f"SELECT {r.select()} FROM {r.table} WHERE world_id = :w AND id = :id", w=world, id=id_)
        if not cur:
            raise not_found(r.label)
        raise conflict(norm(cur))
    return norm(row)


async def soft_delete(c: AsyncConnection, r: Resource, world: uuid.UUID, id_: Any, version: int | None = None) -> None:
    vcond = " AND version = :v" if r.has_version and version is not None else ""
    n = await db.execute(c, f"UPDATE {r.table} SET deleted_at = now() WHERE world_id = :w AND id = :id AND deleted_at IS NULL{vcond}",
                         w=world, id=id_, v=version)
    if not n:
        cur = await db.one(c, f"SELECT {r.select()} FROM {r.table} WHERE world_id = :w AND id = :id", w=world, id=id_)
        if not cur or cur.get("deleted_at"):
            raise not_found(r.label)
        raise conflict(norm(cur))


async def restore(c: AsyncConnection, r: Resource, world: uuid.UUID, id_: Any) -> dict:
    row = await db.one(c, f"UPDATE {r.table} SET deleted_at = NULL WHERE world_id = :w AND id = :id AND deleted_at IS NOT NULL RETURNING {r.select()}",
                       w=world, id=id_)
    if not row:
        raise not_found(r.label)
    return norm(row)


def if_match(value: str | None) -> int | None:
    if value is None:
        return None
    v = value.strip().strip('"').removeprefix("W/").strip('"')
    try:
        return int(v)
    except ValueError:
        return None


# ---- 以下为领域数据模块追加的小工具 ----
def pg_array(v: Iterable[Any] | None) -> str | None:
    """Python 列表 → PostgreSQL 数组字面量（配合 CAST(:x AS text[]) 使用；db.rows 会把 list 转成 JSON，所以先转成字符串）。"""
    if v is None:
        return None
    return "{" + ",".join('"' + str(x).replace("\\", "\\\\").replace('"', '\\"') + '"' for x in v) + "}"


def like_escape(s: str) -> str:
    return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
