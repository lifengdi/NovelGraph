"""恢复任务（job kind=restore，12 节）：把一份备份恢复到同一实例上的**新库**，不覆盖当前库。

顺序（与 ops/restore_drill.sh 一致）：
  1. 超级用户（RESTORE_SUPERUSER_URL）`CREATE DATABASE <target_db>`
  2. 在新库里以超级用户执行 bootstrap（角色已存在时只重跑库级权限、schema 权限、扩展）
  3. 备份是 .age 就先用 AGE_IDENTITY_FILE 解密
  4. `pg_restore --no-owner --no-comments --role=novel_owner --exit-on-error -d <新库>`
  5. CI 守卫（sql/ci_guard.sql 必须 0 行）；校验行数写进任务的 params.counts

任何一步失败：任务标 failed 并写原因；本任务创建的新库会被删掉（不碰已存在的库）。
RESTORE_SUPERUSER_URL 没配置时直接标 failed，原因写明。验证通过后由管理员手动切换 DATABASE_URL。
"""
from __future__ import annotations

import asyncio
import re
import shutil
import subprocess
import tempfile
import uuid
from pathlib import Path

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo
from sqlalchemy.engine import make_url

from app import db, storage
from app.config import get_settings
from ops.bootstrap_db import run_bootstrap

CI_GUARD = Path(__file__).resolve().parent.parent / "sql" / "ci_guard.sql"
TARGET_RE = re.compile(r"^[a-z][a-z0-9_]{2,40}$")
COUNT_TABLES = ("app_user", "world", "entity", "relation", "chapter")


class RestoreError(RuntimeError):
    pass


def _decrypt(src: Path, dst: Path) -> None:
    ident = get_settings().age_identity_file
    if not ident or not Path(ident).is_file():
        raise RestoreError("备份是 age 加密的，需要配置 AGE_IDENTITY_FILE（私钥文件）")
    age = shutil.which("age")
    if not age:
        raise RestoreError("age not found: 请在运行 ops.cron 的机器上安装 age")
    r = subprocess.run([age, "-d", "-i", ident, "-o", str(dst), str(src)], capture_output=True, text=True, timeout=3600)
    if r.returncode:
        raise RestoreError("age 解密失败: " + r.stderr[-200:])


def _pg_restore(target_conninfo: str, dump: Path) -> None:
    exe = shutil.which("pg_restore")
    if not exe:
        raise RestoreError("pg_restore not found: 请在运行 ops.cron 的机器上安装 PostgreSQL 客户端")
    r = subprocess.run([exe, "--no-owner", "--no-comments", "--role=novel_owner", "--exit-on-error", "-d", target_conninfo, str(dump)],
                       capture_output=True, text=True, timeout=7200)
    if r.returncode:
        raise RestoreError("pg_restore 失败: " + (r.stderr or r.stdout)[-300:])


def _restore_sync(su_url: str, target: str, key: str) -> dict:
    """同步执行 1–5 步，返回 {"counts": {...}}。创建目标库之后的任何失败都会删掉这个新库。"""
    created = False
    admin_info = make_conninfo(su_url)
    target_info = make_conninfo(su_url, dbname=target)
    try:
        with psycopg.connect(admin_info, autocommit=True) as c:
            if c.execute("SELECT 1 FROM pg_database WHERE datname = %s", (target,)).fetchone():
                raise RestoreError(f"目标库 {target} 已存在，恢复不会覆盖已有的库")
            c.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(target)))
            created = True
        with psycopg.connect(target_info, autocommit=True) as c:
            run_bootstrap(c)
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "backup.dump"
            src.write_bytes(storage.get(key))
            dump = src
            if key.endswith(".age"):
                dump = Path(td) / "restored.dump"
                _decrypt(src, dump)
            _pg_restore(target_info, dump)
        with psycopg.connect(target_info, autocommit=True) as c:
            bad: list[str] = []
            cur = c.execute(CI_GUARD.read_text(encoding="utf-8"))
            while True:
                if cur.description:
                    bad += [str(r[0]) for r in cur.fetchall()]
                if not cur.nextset():
                    break
            if bad:
                raise RestoreError("CI 守卫有输出，恢复不合格: " + ", ".join(bad[:10]))
            counts = {t: c.execute(sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(t))).fetchone()[0] for t in COUNT_TABLES}
        return {"counts": counts}
    except BaseException:
        if created:
            try:
                with psycopg.connect(admin_info, autocommit=True) as c:
                    c.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(target)))
            except Exception:  # noqa: BLE001
                pass
        raise


async def _finish(job_id: uuid.UUID, ok: bool, msg: str | None, params: dict | None = None) -> None:
    async with db.tx("cron") as c:
        await db.execute(c, "UPDATE job SET status = :s, error = :e, params = params || CAST(:p AS jsonb) WHERE id = :j",
                         s="done" if ok else "failed", e=None if ok else (msg or "")[:500], p=params or {}, j=job_id)


async def process_restore_job(job_id: uuid.UUID) -> str:
    async with db.tx("cron") as c:
        job = await db.one(c, "UPDATE job SET status = 'running' WHERE id = :j AND kind = 'restore' AND status = 'queued' RETURNING id, params", j=job_id)
    if not job:
        return "skipped"
    s = get_settings()
    try:
        params = job["params"] or {}
        target = str(params.get("target_db", ""))
        if not TARGET_RE.match(target):
            raise RestoreError("目标库名不合法")
        if not s.restore_superuser_url:
            raise RestoreError("RESTORE_SUPERUSER_URL 没有配置：恢复需要超级用户连接串来新建目标库并执行 bootstrap")
        if target == make_url(s.cron_database_url).database:
            raise RestoreError("目标库不能是当前库")
        async with db.tx("cron") as c:
            b = await db.one(c, "SELECT status, result_key FROM job WHERE id = CAST(:b AS uuid) AND kind = 'backup'", b=str(params.get("backup_id")))
        if not b or b["status"] != "done" or not b["result_key"] or not storage.exists(b["result_key"]):
            raise RestoreError("备份不存在、未完成或文件已被清理")
        res = await asyncio.to_thread(_restore_sync, s.restore_superuser_url, target, b["result_key"])
        await _finish(job_id, True, None, {"restored_to": target, **res})
        return "done"
    except Exception as e:  # noqa: BLE001
        await _finish(job_id, False, str(e) if isinstance(e, RestoreError) else f"{type(e).__name__}: {e}")
        return "failed"
