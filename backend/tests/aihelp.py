"""AI 模块测试的公共工具：超级用户直连插数据、造世界/用户/设备令牌、模拟 Worker 的 HTTP 客户端。"""
from __future__ import annotations

import hashlib
import secrets
import uuid
from dataclasses import dataclass, field
from typing import Any

import httpx
import psycopg
from psycopg.types.json import Jsonb

from conftest import DBN, HOST, SUPER, Client, make_user
from app.main import app

SUPER_DSN = f"postgresql://{SUPER}@{HOST}/{DBN}"


def sql(q: str, *args: Any) -> list[tuple]:
    with psycopg.connect(SUPER_DSN, autocommit=True) as c:
        cur = c.execute(q, args)
        return cur.fetchall() if cur.description else []


def sql1(q: str, *args: Any) -> Any:
    r = sql(q, *args)
    return r[0][0] if r else None


def worker_client(token: str) -> Client:
    return Client(transport=httpx.ASGITransport(app=app), base_url="http://test/api/v1", headers={"Authorization": f"Bearer {token}"})


@dataclass
class Env:
    w: str
    book: str
    ch: list[str]                       # 3 个章节
    ent: dict[str, str]                 # 名字 → 实体 id
    users: dict[str, str] = field(default_factory=dict)       # 角色名 → user id
    clients: dict[str, Client] = field(default_factory=dict)  # owner / ed / ed2 / vw
    dev: dict[str, Client] = field(default_factory=dict)      # 各角色的设备客户端
    dev_tok: dict[str, str] = field(default_factory=dict)
    dev_id: dict[str, str] = field(default_factory=dict)


def add_entity(w: str, name: str, typ: str = "人物", **kw: Any) -> str:
    eid = str(uuid.uuid4())
    sql("INSERT INTO entity (id, world_id, type, name, aliases, attrs) VALUES (%s, %s, %s, %s, %s, %s)",
        eid, w, typ, name, kw.get("aliases", []), Jsonb(kw.get("attrs", {})))
    return eid


def add_task(w: str, kind: str, user: str, payload: dict | None = None, status: str = "queued", worker: str | None = None,
             attempts: int = 0, lease: str | None = None, priority: int = 5) -> int:
    return sql1("""INSERT INTO ai_task (world_id, kind, payload, priority, status, worker_id, attempts, lease_until, created_by)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s::timestamptz, %s) RETURNING id""",
                w, kind, Jsonb(payload or {}), priority, status, worker, attempts, lease, user)


def add_suggestion(w: str, task: int, kind: str, target: dict, *, seq: int = 1, attempt: int = 1, bv: dict | None = None,
                   ev: dict | None = None, conf: float | None = 0.9) -> int:
    return sql1("""INSERT INTO ai_suggestion (world_id, task_id, attempt, seq, kind, target, base_versions, evidence, confidence)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id""",
                w, task, attempt, seq, kind, Jsonb(target), Jsonb(bv or {}), Jsonb(ev or {}), conf)


def make_device(user_id: str, name: str, scopes: tuple[str, ...] = ("tasks", "chapters:read", "suggestions:write")) -> tuple[str, str]:
    """直接插设备令牌（POST /me/devices 把 scopes 列表当 JSON 字符串传给 text[] 列，目前会 422，见报告）。"""
    tok = "ngd_" + secrets.token_urlsafe(24)
    did = str(uuid.uuid4())
    sql("INSERT INTO device_token (id, user_id, name, token_hash, scopes) VALUES (%s, %s, %s, %s, %s)",
        did, user_id, name, hashlib.sha256(tok.encode()).hexdigest(), list(scopes))
    return tok, did


async def make_env(admin: Client, tag: str, sync: dict | None = None) -> Env:
    """owner = 专用用户；ed / ed2 = editor；vw = viewer；每人一个设备令牌（tasks + chapters:read + suggestions:write）。"""
    owner = await make_user(admin, f"{tag}_owner")      # 不用 admin 建世界：别的测试断言 admin 只有一个世界
    r = await owner.post("/worlds", json={"name": f"{tag}-world"})
    assert r.status_code == 200, r.text
    w = r.json()["id"]
    env = Env(w=w, book=str(uuid.uuid4()), ch=[], ent={})
    env.clients["owner"] = owner
    for role, member in (("ed", "editor"), ("ed2", "editor"), ("vw", "viewer")):
        env.clients[role] = await make_user(admin, f"{tag}_{role}")
        uid = sql1("SELECT id FROM app_user WHERE username = %s", f"{tag}_{role}")
        sql("INSERT INTO world_member (world_id, user_id, role) VALUES (%s, %s, %s)", w, uid, member)
    env.users = {k: str(sql1("SELECT id FROM app_user WHERE username = %s", f"{tag}_{k}")) for k in ("ed", "ed2", "vw", "owner")}
    sql("INSERT INTO book (id, world_id, name) VALUES (%s, %s, '第一卷')", env.book, w)
    for no in (1, 2, 3):
        cid = str(uuid.uuid4())
        sql("INSERT INTO chapter (id, world_id, book_id, no, title) VALUES (%s, %s, %s, %s, %s)", cid, w, env.book, no, f"第{no}章")
        env.ch.append(cid)
    for name, typ in (("沈砚", "人物"), ("葛老", "人物"), ("落枫坊市", "地点"), ("青竹剑", "法宝")):
        env.ent[name] = add_entity(w, name, typ)
    if sync:
        r = await owner.put(f"/worlds/{w}/settings", json={"sync": sync})
        assert r.status_code == 200, r.text
    for role in env.clients:
        env.dev_tok[role], env.dev_id[role] = make_device(env.users[role], f"{tag}-{role}")
        env.dev[role] = worker_client(env.dev_tok[role])
    return env


async def claim(dev: Client, kinds: list[str] | None = None) -> dict | None:
    r = await dev.post("/worker/tasks/claim", json={"kinds": kinds} if kinds else {})
    assert r.status_code == 200, r.text
    return r.json()["task"]
