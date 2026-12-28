"""备份（12 节、16.8）：以 novel_backup 身份 `pg_dump -Fc --enable-row-security`，装了 age 并配置了接收公钥就加密，
写入对象存储 backups/<job>.dump(.age)，记录大小。pg_dump 不存在、age 配了公钥却没装时，任务标 failed 并写原因，并通知管理员。

  python -m ops.backup        立即做一次备份（建一条 backup 任务并执行）
"""
from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

from app import db, storage
from app.config import get_settings


def _dump(path: Path) -> None:
    s = get_settings()
    exe = shutil.which("pg_dump")
    if not exe:
        raise RuntimeError("pg_dump not found: 请在运行 ops.cron 的机器上安装 PostgreSQL 客户端")
    url = s.backup_database_url.replace("postgresql+psycopg://", "postgresql://")
    r = subprocess.run([exe, "-Fc", "--enable-row-security", "-d", url, "-f", str(path)], capture_output=True, text=True, timeout=3600)
    if r.returncode:
        raise RuntimeError("pg_dump failed: " + (r.stderr or r.stdout)[-300:].replace(s.backup_database_url, "<url>"))


def _encrypt(src: Path, dst: Path) -> bool:
    rcpt = get_settings().backup_age_recipient
    if not rcpt:
        return False
    age = shutil.which("age")
    if not age:
        raise RuntimeError("age not found: 已配置 BACKUP_AGE_RECIPIENT，但没有安装 age，不写未加密的备份")
    r = subprocess.run([age, "-r", rcpt, "-o", str(dst), str(src)], capture_output=True, text=True, timeout=3600)
    if r.returncode:
        raise RuntimeError("age failed: " + r.stderr[-200:])
    return True


async def process_backup_job(job_id: uuid.UUID) -> str:
    async with db.tx("cron") as c:
        job = await db.one(c, "UPDATE job SET status = 'running' WHERE id = :j AND kind = 'backup' AND status = 'queued' RETURNING id", j=job_id)
    if not job:
        return "skipped"
    try:
        with tempfile.TemporaryDirectory() as td:
            raw = Path(td) / "backup.dump"
            await asyncio.to_thread(_dump, raw)
            enc = Path(td) / "backup.dump.age"
            encrypted = await asyncio.to_thread(_encrypt, raw, enc)
            key = f"backups/{job_id}.dump" + (".age" if encrypted else "")
            size = storage.put_file(key, enc if encrypted else raw)
        async with db.tx("cron") as c:
            await db.execute(c, """UPDATE job SET status = 'done', result_key = :k, size_bytes = :s, error = NULL,
                                   params = params || CAST(:p AS jsonb) WHERE id = :j""", k=key, s=size, p={"encrypted": encrypted}, j=job_id)
        return "done"
    except Exception as e:  # noqa: BLE001
        async with db.tx("cron") as c:
            await db.execute(c, "UPDATE job SET status = 'failed', error = :e WHERE id = :j", e=str(e)[:500], j=job_id)
            await db.execute(c, """INSERT INTO notification (user_id, kind, title)
                                   SELECT id, 'backup_failed', '备份失败：' || left(:e, 150) FROM app_user WHERE is_admin AND NOT disabled""", e=str(e))
        return "failed"


async def backup_now() -> str:
    jid = uuid.uuid4()
    async with db.tx("cron") as c:
        await db.execute(c, "INSERT INTO job (id, kind, params) VALUES (:id, 'backup', CAST(:p AS jsonb))", id=jid, p={"manual": True})
    st = await process_backup_job(jid)
    async with db.tx("cron") as c:
        j = await db.one(c, "SELECT status, size_bytes, error, result_key FROM job WHERE id = :j", j=jid)
    print(f"backup {jid}: {j['status']} {j['result_key'] or ''} {j['size_bytes'] or ''} {j['error'] or ''}")
    return st


def main() -> int:
    async def go():
        try:
            return await backup_now()
        finally:
            await db.dispose_all()
    return 0 if asyncio.run(go()) == "done" else 1


if __name__ == "__main__":
    sys.exit(main())
