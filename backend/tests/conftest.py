"""测试夹具：每次测试会话新建数据库 ngtest，跑 3.2 第一步 + 全部迁移，然后用 ASGI 直接调 App。

需要本机有开发库容器（见 README：docker run ... -p 127.0.0.1:55432:5432 pgvector/pgvector:pg17）。
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

import psycopg
import pytest

ROOT = Path(__file__).resolve().parent.parent
HOST = os.environ.get("NG_TEST_PG", "127.0.0.1:55432")
SUPER = os.environ.get("NG_TEST_SUPER", "postgres:devsuper")
DBN = os.environ.get("NG_TEST_DB", "ngtest")   # 并行开发时每人用自己的库名

os.environ.update({
    "DATABASE_URL": f"postgresql+psycopg://novel_app:dev_app@{HOST}/{DBN}",
    "AUTH_DATABASE_URL": f"postgresql+psycopg://novel_auth:dev_auth@{HOST}/{DBN}",
    "CRON_DATABASE_URL": f"postgresql+psycopg://novel_cron:dev_cron@{HOST}/{DBN}",
    "BACKUP_DATABASE_URL": f"postgresql://novel_backup:dev_backup@{HOST}/{DBN}",
    "SETUP_TOKEN_FILE": tempfile.mkdtemp() + "/setup-token",
    "OBJECT_STORE_DIR": tempfile.mkdtemp(),
    "GLOBAL_RATE_PER_MINUTE": "100000",
})


def _prepare_db() -> None:
    with psycopg.connect(f"postgresql://{SUPER}@{HOST}/postgres", autocommit=True) as c:
        c.execute(f"DROP DATABASE IF EXISTS {DBN} WITH (FORCE)")
        c.execute(f"CREATE DATABASE {DBN}")
    env = dict(os.environ, SUPERUSER_DATABASE_URL=f"postgresql://{SUPER}@{HOST}/{DBN}",
               NG_ROLE_PASSWORDS="novel_app=dev_app,novel_auth=dev_auth,novel_migrator=dev_migrator,novel_cron=dev_cron,novel_backup=dev_backup",
               MIGRATOR_DATABASE_URL=f"postgresql+psycopg://novel_migrator:dev_migrator@{HOST}/{DBN}")
    for cmd in ([sys.executable, "-m", "ops.bootstrap_db"], [sys.executable, "-m", "alembic", "upgrade", "head"]):
        r = subprocess.run(cmd, cwd=ROOT, env=env, capture_output=True, text=True)
        if r.returncode:
            raise RuntimeError(r.stdout + r.stderr)
    # 角色已存在时 bootstrap 只重跑库级权限；扩展要在新库里装（000 脚本里的 CREATE EXTENSION）
    with psycopg.connect(f"postgresql://{SUPER}@{HOST}/{DBN}", autocommit=True) as c:
        c.execute("CREATE EXTENSION IF NOT EXISTS vector")


_prepare_db()

import httpx  # noqa: E402

from app.main import app  # noqa: E402
from app.routers.auth import ensure_setup_token  # noqa: E402


class Client(httpx.AsyncClient):
    csrf: str = ""

    async def request(self, method, url, **kw):  # type: ignore[override]
        h = dict(kw.pop("headers", None) or {})
        if self.csrf:
            h.setdefault("X-CSRF-Token", self.csrf)
        r = await super().request(method, url, headers=h, **kw)
        try:
            j = r.json()
            if isinstance(j, dict) and j.get("csrf"):
                self.csrf = j["csrf"]
        except Exception:  # noqa: BLE001
            pass
        return r


def new_client() -> Client:
    return Client(transport=httpx.ASGITransport(app=app), base_url="http://test/api/v1")


@pytest.fixture(scope="session")
async def admin() -> Client:
    tok = ensure_setup_token()
    c = new_client()
    r = await c.post("/setup", json={"token": tok, "username": "admin", "password": "admin-password-1"})
    assert r.status_code == 200, r.text
    return c


async def make_user(admin: Client, name: str) -> Client:
    r = await admin.post("/admin/users", json={"username": name, "password": f"{name}-password-1"})
    assert r.status_code == 200, r.text
    c = new_client()
    r = await c.post("/auth/login", json={"username": name, "password": f"{name}-password-1"})
    assert r.status_code == 200, r.text
    if r.json().get("must_change_password"):
        pass
    return c
