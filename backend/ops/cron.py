"""定时任务（12 节清单），全部以 novel_cron 身份执行。

  python -m ops.cron            常驻：每分钟一轮；每小时、每天（03:00）、每月（1 日 03:00）的任务到点才跑
  python -m ops.cron --once     只跑"每分钟"那一组一轮
  python -m ops.cron --once --all   把每小时/每天/每月的任务也各跑一遍（运维手动触发、测试用）

H3/H8：清除世界、注销账号的任务**不要**先改成 running——`purge_world()` / `anonymize_user()` 要求状态是 queued。
先 `CALL`，再读任务状态；只有 done 才删对象存储前缀；failed 通知发起人。
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import os
import shutil
import subprocess
import sys
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import text

from app import db, storage, sysconf
from app.config import get_settings
from app.services import exporter, importer

log = logging.getLogger("ops.cron")
WAIT = "24 hours"


# ---------------- 每分钟 ----------------
async def reclaim_leases() -> int:
    """租约过期的 running 任务：attempts >= max_attempts 改 dead，其余回到 queued（18.2）。"""
    async with db.tx("cron") as c:
        return await db.execute(c, """UPDATE ai_task SET
              status = CASE WHEN attempts >= max_attempts THEN 'dead' ELSE 'queued' END,
              lease_until = NULL, worker_id = NULL,
              error = CASE WHEN attempts >= max_attempts THEN coalesce(error, 'lease expired too many times') ELSE error END,
              finished_at = CASE WHEN attempts >= max_attempts THEN now() ELSE finished_at END
            WHERE status = 'running' AND lease_until < now()""")


async def _notify(c, user, world, kind: str, title: str) -> None:
    await db.execute(c, "INSERT INTO notification (user_id, world_id, kind, title) VALUES (:u, :w, :k, :t)", u=user, w=world, k=kind, t=title[:200])


async def _call_purge(world: uuid.UUID, job: uuid.UUID, creator: uuid.UUID) -> str:
    async with db.tx("cron", extra={"app.user_id": str(creator)}) as c:       # 先设发起人，审计才记得下来
        await c.execute(text("CALL purge_world(:w, :j)"), {"w": world, "j": job})
        return await db.scalar(c, "SELECT status FROM job WHERE id = :j", j=job)


async def _call_anonymize(user: uuid.UUID, job: uuid.UUID) -> str:
    async with db.tx("cron", extra={"app.user_id": str(user)}) as c:
        await c.execute(text("CALL anonymize_user(:u, :j)"), {"u": user, "j": job})
        return await db.scalar(c, "SELECT status FROM job WHERE id = :j", j=job)


async def purge_worlds() -> dict:
    await sweep_pending_storage()
    res = {"done": 0, "failed": 0}
    async with db.tx("cron") as c:
        jobs = await db.rows(c, f"""SELECT id, world_id, created_by FROM job WHERE kind = 'purge_world' AND status = 'queued'
                                     AND created_at < now() - interval '{WAIT}' ORDER BY created_at LIMIT 20""")
    for j in jobs:
        try:
            st = await _call_purge(j["world_id"], j["id"], j["created_by"])
        except Exception as e:  # noqa: BLE001
            log.exception("purge_world failed")
            st, err = "failed", f"{type(e).__name__}: {e}"[:500]
            async with db.tx("cron") as c:
                await db.execute(c, "UPDATE job SET status = 'failed', error = :e WHERE id = :j AND status = 'queued'", e=err, j=j["id"])
        if st == "done":
            await _purge_storage(j["id"], j["world_id"])             # 只有数据库确认清除成功才删对象存储
            res["done"] += 1
        else:
            res["failed"] += 1
            async with db.tx("cron") as c:
                await _notify(c, j["created_by"], j["world_id"], "purge_failed", "清除世界没有执行：授权已失效或被拒绝，世界数据保持原样")
    return res


async def _purge_storage(job: uuid.UUID, world: uuid.UUID) -> None:
    storage.delete_prefix(f"worlds/{world}/")
    async with db.tx("cron") as c:
        await db.execute(c, "UPDATE job SET params = params - 'storage_pending' WHERE id = :j", j=job)


async def sweep_pending_storage() -> int:
    """G6：数据库已清除、但对象存储前缀因崩溃没删掉的世界（params.storage_pending）补删。"""
    async with db.tx("cron") as c:
        jobs = await db.rows(c, """SELECT id, params->>'purged_world' AS w FROM job
                                    WHERE kind = 'purge_world' AND status = 'done' AND params->'storage_pending' IS NOT NULL LIMIT 50""")
    for j in jobs:
        if j["w"]:
            await _purge_storage(j["id"], uuid.UUID(j["w"]))
        else:
            async with db.tx("cron") as c:
                await db.execute(c, "UPDATE job SET params = params - 'storage_pending' WHERE id = :j", j=j["id"])
    return len(jobs)


async def delete_accounts() -> dict:
    res = {"done": 0, "failed": 0}
    async with db.tx("cron") as c:
        jobs = await db.rows(c, f"""SELECT id, created_by FROM job WHERE kind = 'delete_account' AND status = 'queued'
                                     AND created_at < now() - interval '{WAIT}' ORDER BY created_at LIMIT 20""")
    for j in jobs:
        try:
            st = await _call_anonymize(j["created_by"], j["id"])
        except Exception as e:  # noqa: BLE001      H8：异常捕获后标 failed、写 error，不让任务每分钟重试
            log.exception("anonymize_user failed")
            st = "failed"
            async with db.tx("cron") as c:
                await db.execute(c, "UPDATE job SET status = 'failed', error = :e WHERE id = :j AND status = 'queued'", e=f"{type(e).__name__}: {e}"[:500], j=j["id"])
                await _notify(c, j["created_by"], None, "account_delete_failed", "注销失败，请联系管理员")
        res["done" if st == "done" else "failed"] += 1
    return res


async def run_queued_jobs() -> dict:
    """排队中的导出 / 导入（大文件）、备份和恢复任务。导入导出以发起人身份执行（job_progress 要求调用者是创建者）。"""
    res = {"export": 0, "import": 0, "backup": 0, "restore": 0}
    async with db.tx("cron") as c:
        jobs = await db.rows(c, "SELECT id, kind, created_by FROM job WHERE kind IN ('export','import','backup','restore') AND status = 'queued' ORDER BY created_at LIMIT 10")
    for j in jobs:
        try:
            if j["kind"] == "export":
                await exporter.process_export_job(j["id"], j["created_by"])
            elif j["kind"] == "import":
                await importer.process_import_job(j["id"], j["created_by"])
            elif j["kind"] == "restore":
                from ops.restore import process_restore_job
                await process_restore_job(j["id"])
            else:
                from ops.backup import process_backup_job
                await process_backup_job(j["id"])
        except Exception:  # noqa: BLE001
            log.exception("job %s (%s) failed", j["id"], j["kind"])
            async with db.tx("cron") as c:
                await db.execute(c, "UPDATE job SET status = 'failed', error = 'unexpected error' WHERE id = :j AND status IN ('queued','running')", j=j["id"])
        res[j["kind"]] += 1
    return res


async def scheduled_backup(now: datetime | None = None) -> int:
    """系统设置 backup_schedule = {enabled, time: "HH:MM", retention}：到点（本机时区）且今天还没有定时备份就建一条 backup 任务。"""
    cfg = await sysconf.get("backup_schedule", None, kind="cron")
    if not isinstance(cfg, dict) or not cfg.get("enabled"):
        return 0
    now = now or datetime.now().astimezone()
    try:
        hh, mm = str(cfg.get("time", "03:00")).split(":")
        due = now.replace(hour=int(hh), minute=int(mm), second=0, microsecond=0)
    except ValueError:
        return 0
    if now < due:
        return 0
    async with db.tx("cron") as c:
        if await db.scalar(c, "SELECT 1 FROM job WHERE kind = 'backup' AND params->'scheduled' IS NOT NULL AND created_at >= :d LIMIT 1", d=due):
            return 0
        if await db.scalar(c, "SELECT 1 FROM job WHERE kind = 'backup' AND status IN ('queued','running') LIMIT 1"):
            return 0
        await db.execute(c, "INSERT INTO job (id, kind, params) VALUES (:id, 'backup', CAST(:p AS jsonb))", id=uuid.uuid4(), p={"scheduled": True})
    return 1


async def prune_backups() -> int:
    """备份保留 backup_schedule.retention 天（默认 14）：过期的备份文件和任务一起删。"""
    cfg = await sysconf.get("backup_schedule", None, kind="cron")
    days = _pos_int(cfg.get("retention") if isinstance(cfg, dict) else None, 14)
    async with db.tx("cron") as c:
        old = await db.rows(c, "SELECT id, result_key FROM job WHERE kind = 'backup' AND status IN ('done','failed') AND created_at < now() - make_interval(days => :d)", d=days)
        for j in old:
            if j["result_key"]:
                storage.delete(j["result_key"])
            await db.execute(c, "DELETE FROM job WHERE id = :j", j=j["id"])
    return len(old)


def _pos_int(v, default: int) -> int:
    try:
        n = int(v)
    except (TypeError, ValueError):
        return default
    return n if n >= 1 else default


# ---------------- 每小时 ----------------
async def hourly() -> dict:
    async with db.tx("cron") as c:
        a = await db.execute(c, "DELETE FROM login_attempt WHERE at < now() - interval '24 hours'")
        s = await db.execute(c, """DELETE FROM user_session WHERE expires_at < now()
                                    OR last_seen_at < now() - make_interval(mins => :m)""", m=get_settings().session_idle_minutes)
    return {"login_attempt": a, "sessions": s}


# ---------------- 每天 ----------------
# 回收站：软删除超过 30 天的彻底删除。先删子表/置空引用，再删父表（外键顺序）
_OLD = "deleted_at < now() - interval '30 days'"
RECYCLE_STEPS = [
    # 章节：事件、状态、修订等依赖章节
    f"UPDATE foreshadow SET plant_event = NULL WHERE plant_event IN (SELECT e.id FROM event e WHERE e.chapter_id IN (SELECT id FROM chapter WHERE {_OLD}) OR e.{_OLD})",
    f"UPDATE foreshadow SET payoff_event = NULL WHERE payoff_event IN (SELECT e.id FROM event e WHERE e.chapter_id IN (SELECT id FROM chapter WHERE {_OLD}) OR e.{_OLD})",
    f"DELETE FROM event_role WHERE event_id IN (SELECT e.id FROM event e WHERE e.chapter_id IN (SELECT id FROM chapter WHERE {_OLD}) OR e.{_OLD})",
    f"DELETE FROM event WHERE chapter_id IN (SELECT id FROM chapter WHERE {_OLD}) OR {_OLD}",
    f"DELETE FROM entity_state WHERE chapter_id IN (SELECT id FROM chapter WHERE {_OLD}) OR {_OLD}",
    f"DELETE FROM chapter_para_hash WHERE chapter_id IN (SELECT id FROM chapter WHERE {_OLD})",
    f"DELETE FROM chapter_revision WHERE chapter_id IN (SELECT id FROM chapter WHERE {_OLD})",
    f"DELETE FROM sync_batch WHERE chapter_id IN (SELECT id FROM chapter WHERE {_OLD})",
    f"DELETE FROM chapter WHERE {_OLD}",
    # 书：连带它还没删的章节依赖
    f"UPDATE foreshadow SET book_id = NULL WHERE book_id IN (SELECT id FROM book WHERE {_OLD})",
    f"UPDATE map_feature SET book_id = NULL WHERE book_id IN (SELECT id FROM book WHERE {_OLD})",
    f"DELETE FROM relation WHERE book_id IN (SELECT id FROM book WHERE {_OLD})",
    f"DELETE FROM appearance WHERE book_id IN (SELECT id FROM book WHERE {_OLD})",
    f"DELETE FROM outline_arc WHERE volume_id IN (SELECT id FROM outline_volume WHERE {_OLD} OR book_id IN (SELECT id FROM book WHERE {_OLD}))",
    f"DELETE FROM outline_volume WHERE {_OLD} OR book_id IN (SELECT id FROM book WHERE {_OLD})",
    f"DELETE FROM book WHERE {_OLD} AND NOT EXISTS (SELECT 1 FROM chapter c WHERE c.book_id = book.id)",
    # 实体：所有引用先清掉
    f"DELETE FROM relation WHERE {_OLD} OR src IN (SELECT id FROM entity WHERE {_OLD}) OR dst IN (SELECT id FROM entity WHERE {_OLD})",
    f"DELETE FROM appearance WHERE {_OLD} OR entity_id IN (SELECT id FROM entity WHERE {_OLD})",
    f"DELETE FROM event_role WHERE {_OLD} OR entity_id IN (SELECT id FROM entity WHERE {_OLD})",
    f"DELETE FROM entity_state WHERE entity_id IN (SELECT id FROM entity WHERE {_OLD})",
    f"DELETE FROM foreshadow_entity WHERE {_OLD} OR entity_id IN (SELECT id FROM entity WHERE {_OLD})",
    f"DELETE FROM entity_embedding WHERE entity_id IN (SELECT id FROM entity WHERE {_OLD})",
    f"UPDATE map_feature SET entity_id = NULL WHERE entity_id IN (SELECT id FROM entity WHERE {_OLD})",
    f"UPDATE event SET location_id = NULL WHERE location_id IN (SELECT id FROM entity WHERE {_OLD})",
    f"UPDATE chapter SET pov_entity = NULL WHERE pov_entity IN (SELECT id FROM entity WHERE {_OLD})",
    f"DELETE FROM entity WHERE {_OLD}",
    # 伏笔、地图
    f"DELETE FROM foreshadow_step WHERE foreshadow_id IN (SELECT id FROM foreshadow WHERE {_OLD})",
    f"DELETE FROM foreshadow_entity WHERE foreshadow_id IN (SELECT id FROM foreshadow WHERE {_OLD})",
    f"DELETE FROM foreshadow WHERE {_OLD}",
    f"DELETE FROM map_feature WHERE {_OLD} OR layer_id IN (SELECT id FROM map_layer WHERE {_OLD})",
    f"UPDATE map_layer SET parent_id = NULL WHERE parent_id IN (SELECT id FROM map_layer WHERE {_OLD})",
    f"DELETE FROM map_layer WHERE {_OLD}",
]
FINISHED = "('done','failed','dead','cancelled')"


async def daily() -> dict:
    out: dict[str, int] = {}
    async with db.tx("cron") as c:
        n = 0
        for sql in RECYCLE_STEPS:
            n += await db.execute(c, sql)
        out["recycle_rows"] = n
    async with db.tx("cron") as c:       # 已完成的 ai_task：先删已处理的建议，仍有待审核建议的任务保留
        await db.execute(c, f"""DELETE FROM ai_suggestion s USING ai_task t WHERE s.task_id = t.id AND t.status IN {FINISHED}
                                 AND coalesce(t.finished_at, t.created_at) < now() - interval '30 days' AND s.status <> 'pending'""")
        out["ai_task"] = await db.execute(c, f"""DELETE FROM ai_task t WHERE t.status IN {FINISHED}
                                 AND coalesce(t.finished_at, t.created_at) < now() - interval '30 days'
                                 AND NOT EXISTS (SELECT 1 FROM ai_suggestion s WHERE s.task_id = t.id)""")
    async with db.tx("cron") as c:       # job：先收集文件，数据库删成功后再删对象
        old = await db.rows(c, f"""SELECT id, result_key FROM job WHERE status IN ('done','failed','cancelled') AND created_at < now() - interval '30 days'
                                    AND kind NOT IN ('purge_world', 'delete_account')""")
        out["job"] = await db.execute(c, "DELETE FROM job WHERE id = ANY(CAST(:ids AS uuid[]))", ids="{" + ",".join(str(j["id"]) for j in old) + "}")
        out["job_files"] = 0
        for j in old:
            for k in (j["result_key"],):
                if k:
                    storage.delete(k); out["job_files"] += 1   # noqa: E702
        exp = await db.rows(c, "SELECT id, result_key FROM job WHERE kind = 'export' AND result_key IS NOT NULL AND expires_at < now()")
        for j in exp:
            storage.delete(j["result_key"])
            await db.execute(c, "UPDATE job SET result_key = NULL WHERE id = :j", j=j["id"])
        out["export_expired"] = len(exp)
    async with db.tx("cron") as c:
        out["notification"] = await db.execute(c, "DELETE FROM notification WHERE read_at < now() - interval '90 days'")
        # R28：保留最近 200 版，另外每天保留当天最后一版，保留 1 年
        out["chapter_revision"] = await db.execute(c, """
            WITH r AS (SELECT chapter_id, version, created_at,
                              row_number() OVER (PARTITION BY chapter_id ORDER BY version DESC) AS rn,
                              row_number() OVER (PARTITION BY chapter_id, date_trunc('day', created_at) ORDER BY version DESC) AS dn
                         FROM chapter_revision)
            DELETE FROM chapter_revision c USING r WHERE c.chapter_id = r.chapter_id AND c.version = r.version
               AND r.rn > 200 AND NOT (r.dn = 1 AND r.created_at > now() - interval '1 year')""")
    out["backup_pruned"] = await prune_backups()
    # 审计保留天数（系统设置 audit_retention_days，默认 365，最少 30）
    days = max(30, _pos_int(await sysconf.get("audit_retention_days", 365, kind="cron"), 365))
    async with db.tx("cron") as c:
        out["audit_log"] = await db.execute(c, "DELETE FROM audit_log WHERE at < now() - make_interval(days => :d)", d=days)
    return out


# ---------------- 每月 ----------------
async def monthly() -> dict:
    out: dict = {}
    async with db.tx("cron") as c:
        await c.execute(text("CALL ensure_history_partitions(12)"))
    async with db.tx("cron") as c:       # 超过 24 个月的 history 月分区整块删除
        parts = await db.rows(c, """SELECT c.relname FROM pg_inherits i JOIN pg_class c ON c.oid = i.inhrelid
                                     WHERE i.inhparent = 'public.history'::regclass AND c.relname ~ '^history_[0-9]{4}_[0-9]{2}$'""")
        cutoff = await db.scalar(c, "SELECT to_char(date_trunc('month', now()) - interval '24 months', 'YYYY_MM')")
        dropped = []
        for r in parts:
            if r["relname"][len("history_"):] < cutoff:
                await c.execute(text(f'DROP TABLE public."{r["relname"]}"'))
                dropped.append(r["relname"])
        out["history_dropped"] = dropped
    return out


# ---------------- 调度 ----------------
async def run_once(all_groups: bool = False) -> dict:
    out = {"reclaimed": await reclaim_leases(), "purge": await purge_worlds(), "accounts": await delete_accounts(),
           "backup_scheduled": await scheduled_backup(), "jobs": await run_queued_jobs()}
    if all_groups:
        out["hourly"], out["daily"], out["monthly"] = await hourly(), await daily(), await monthly()
    return out


async def serve() -> None:
    last: dict[str, tuple] = {}
    while True:
        now = datetime.now(timezone.utc)
        try:
            await run_once(False)
            for name, fn, key in (("hourly", hourly, (now.date(), now.hour)),
                                  ("daily", daily, now.date() if now.hour >= 3 else None),
                                  ("monthly", monthly, (now.year, now.month) if now.day == 1 and now.hour >= 3 else None)):
                if key is not None and last.get(name) != key:
                    log.info("%s: %s", name, await fn())
                    last[name] = key
        except Exception:  # noqa: BLE001
            log.exception("cron round failed")
        await asyncio.sleep(max(1.0, 60 - (datetime.now(timezone.utc) - now).total_seconds()))


def main() -> int:
    ap = argparse.ArgumentParser(prog="python -m ops.cron")
    ap.add_argument("--once", action="store_true", help="只跑一轮就退出")
    ap.add_argument("--all", action="store_true", help="配合 --once：把每小时/每天/每月的任务也跑一遍")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")

    async def go():
        try:
            if a.once:
                print(await run_once(a.all))
            else:
                await serve()
        finally:
            await db.dispose_all()
    asyncio.run(go())
    return 0


if __name__ == "__main__":
    sys.exit(main())
