"""定时任务（ops.cron）、备份、管理命令、指标。"""
import uuid
from pathlib import Path

from analysis_helpers import Seed, mkworld, su, uid
from conftest import make_user, new_client

from app import db, storage
from app.config import get_settings
from ops import admin_cli, backup, cron


async def jobrow(j):
    async with db.tx("cron") as c:
        return await db.one(c, "SELECT status, error, world_id FROM job WHERE id = :j", j=j)


def objects_exist(w) -> bool:
    return (Path(get_settings().object_store_dir) / "worlds" / str(w)).exists()


async def test_reclaim_leases(admin):
    w = await mkworld(admin, "cron-租约")
    ids = su("""INSERT INTO ai_task (world_id, kind, payload, status, attempts, max_attempts, lease_until)
                VALUES (%s, 'summarize', '{}', 'running', 1, 3, now() - interval '1 minute'),
                       (%s, 'summarize', '{}', 'running', 3, 3, now() - interval '1 minute'),
                       (%s, 'summarize', '{}', 'running', 1, 3, now() + interval '1 minute') RETURNING id""", w, w, w)
    a, b, c = (r[0] for r in ids)
    assert await cron.reclaim_leases() >= 2
    st = {r[0]: r[1] for r in su("SELECT id, status FROM ai_task WHERE world_id = %s", w)}
    assert st == {a: "queued", b: "dead", c: "running"}


async def test_purge_world_waits_24h_then_deletes_objects(admin):
    w = await mkworld(admin, "cron-清除")
    other = await mkworld(admin, "cron-保留")
    storage.put(f"worlds/{w}/exports/x.zip", b"data")
    storage.put(f"worlds/{w}/maps/m.png", b"png")
    storage.put(f"worlds/{other}/exports/y.zip", b"keep")
    s = Seed(await uid(admin), w)
    await s.entity("人物", "将被清除")
    jid = uuid.uuid4()
    # 不走 POST /worlds/{w}/purge：那个接口用了数据库保留的审计前缀 world.purge（worlds.py 的问题，报告里写明）；这里直接以 owner 身份插任务
    await s.run("INSERT INTO job (id, world_id, kind, created_by) VALUES (:id, :w, 'purge_world', :u)", id=jid, w=w, u=s.u)

    assert (await cron.purge_worlds()) == {"done": 0, "failed": 0}              # 不满 24 小时：什么都不做
    assert (await jobrow(jid))["status"] == "queued" and objects_exist(w)
    assert su("SELECT count(*) FROM world WHERE id = %s", w)[0][0] == 1

    su("UPDATE job SET created_at = now() - interval '25 hours' WHERE id = %s", jid)       # 回填时间（超级用户）
    res = await cron.purge_worlds()
    assert res["done"] >= 1
    assert (await jobrow(jid))["status"] == "done"
    assert su("SELECT count(*) FROM world WHERE id = %s", w)[0][0] == 0
    assert not objects_exist(w) and objects_exist(other)                       # 数据库清除成功才删对象存储
    assert su("SELECT count(*) FROM audit_log WHERE action = 'world.purge' AND target = %s", str(w))[0][0] == 1


async def test_purge_refused_keeps_objects_and_notifies(admin):
    w = await mkworld(admin, "cron-拒绝")
    ed = await make_user(admin, "cron_purge_editor")
    edid = await uid(ed)
    su("INSERT INTO world_member (world_id, user_id, role) VALUES (%s, %s, 'editor')", w, edid)
    storage.put(f"worlds/{w}/exports/x.zip", b"data")
    # 发起人不是 owner（比如被降级）：purge_world() 只标 failed、不抛错
    jid = uuid.uuid4()
    su("INSERT INTO job (id, world_id, kind, created_by, created_at) VALUES (%s, %s, 'purge_world', %s, now() - interval '30 hours')", jid, w, edid)
    res = await cron.purge_worlds()
    assert res["failed"] >= 1
    j = await jobrow(jid)
    assert j["status"] == "failed" and "not authorized" in j["error"]
    assert su("SELECT count(*) FROM world WHERE id = %s", w)[0][0] == 1 and objects_exist(w)      # 世界和附件都还在
    n = su("SELECT count(*) FROM notification WHERE user_id = %s AND kind = 'purge_failed'", edid)[0][0]
    assert n == 1


async def test_delete_account_failures_marked_failed(admin, monkeypatch):
    # 唯一 owner 注销：存储过程自己标 failed 并通知
    sole = await make_user(admin, "cron_sole_owner")
    sole_id = await uid(sole)
    await mkworld(sole, "唯一所有者的世界")
    j1 = uuid.uuid4()
    su("""INSERT INTO job (id, kind, created_by, params, created_at)
          VALUES (%s, 'delete_account', %s, %s, now() - interval '30 hours')""", j1, sole_id, f'{{"user_id": "{sole_id}"}}')
    # 没到 24 小时的不处理
    fresh = await make_user(admin, "cron_fresh")
    j_fresh = uuid.uuid4()
    su("INSERT INTO job (id, kind, created_by, params) VALUES (%s, 'delete_account', %s, %s)", j_fresh, await uid(fresh), f'{{"user_id": "{await uid(fresh)}"}}')
    # 过程抛异常：捕获后标 failed 写 error，不会留在 queued 每分钟重试
    boom = await make_user(admin, "cron_boom")
    boom_id = await uid(boom)
    j2 = uuid.uuid4()
    su("""INSERT INTO job (id, kind, created_by, params, created_at)
          VALUES (%s, 'delete_account', %s, %s, now() - interval '30 hours')""", j2, boom_id, f'{{"user_id": "{boom_id}"}}')

    real = cron._call_anonymize

    async def flaky(user, job):
        if user == boom_id:
            raise RuntimeError("disk on fire")
        return await real(user, job)
    monkeypatch.setattr(cron, "_call_anonymize", flaky)
    await cron.delete_accounts()
    r1, r2 = await jobrow(j1), await jobrow(j2)
    assert r1["status"] == "failed" and "sole owner" in r1["error"]
    assert r2["status"] == "failed" and "disk on fire" in r2["error"]
    assert (await jobrow(j_fresh))["status"] == "queued"
    assert su("SELECT count(*) FROM notification WHERE user_id = %s AND kind = 'account_delete_failed'", sole_id)[0][0] == 1
    assert su("SELECT count(*) FROM notification WHERE user_id = %s AND kind = 'account_delete_failed'", boom_id)[0][0] == 1
    assert su("SELECT username FROM app_user WHERE id = %s", sole_id)[0][0] == "cron_sole_owner"        # 没被注销

    # 正常注销：匿名化、会话和成员关系清掉、任务 done
    monkeypatch.setattr(cron, "_call_anonymize", real)
    j3 = uuid.uuid4()
    gone = await make_user(admin, "cron_leaving")
    gone_id = await uid(gone)
    su("""INSERT INTO job (id, kind, created_by, params, created_at)
          VALUES (%s, 'delete_account', %s, %s, now() - interval '30 hours')""", j3, gone_id, f'{{"user_id": "{gone_id}"}}')
    res = await cron.delete_accounts()
    assert res["done"] >= 1 and (await jobrow(j3))["status"] == "done"
    assert su("SELECT username, disabled FROM app_user WHERE id = %s", gone_id)[0] == (f"deleted-{gone_id.hex}", True)


async def test_hourly_and_daily_cleanup(admin):
    w = await mkworld(admin, "cron-清理")
    s = Seed(await uid(admin), w)
    user = await uid(admin)
    # 每小时：login_attempt > 24h、过期会话
    su("INSERT INTO login_attempt (key, at, success) VALUES ('ip:9.9.9.9', now() - interval '25 hours', false), ('ip:9.9.9.8', now(), false)")
    su("INSERT INTO user_session (token_hash, user_id, csrf_token, expires_at) VALUES ('expired-x', %s, 'c', now() - interval '1 hour')", user)
    res = await cron.hourly()
    assert res["login_attempt"] >= 1 and res["sessions"] >= 1
    assert su("SELECT count(*) FROM login_attempt WHERE key = 'ip:9.9.9.8'")[0][0] == 1
    assert su("SELECT count(*) FROM user_session WHERE token_hash = 'expired-x'")[0][0] == 0

    # 每天：回收站。实体被软删除 31 天，还有关系引用它；29 天的保留
    old = await s.entity("人物", "旧的")
    young = await s.entity("人物", "新的")
    friend = await s.entity("人物", "朋友")
    book = await s.book("B")
    ch = await s.chapter(book, 1, 100)
    await s.relation(old, friend, "朋友", book, None)
    await s.state(old, ch, {"存活": True})
    await s.event(ch, "事件", {old: "主角", friend: "配角"})
    su("UPDATE entity SET deleted_at = now() - interval '31 days' WHERE id = %s", old)
    su("UPDATE entity SET deleted_at = now() - interval '29 days' WHERE id = %s", young)
    # 已完成的 ai_task（>30 天）连同已处理建议删除；还有待审核建议的保留
    t = su("""INSERT INTO ai_task (world_id, kind, payload, status, finished_at) VALUES
              (%s, 'summarize', '{}', 'done', now() - interval '31 days'), (%s, 'summarize', '{}', 'done', now() - interval '31 days'),
              (%s, 'summarize', '{}', 'done', now() - interval '1 day') RETURNING id""", w, w, w)
    t_old, t_pending, t_new = (r[0] for r in t)
    su("""INSERT INTO ai_suggestion (world_id, task_id, attempt, seq, kind, target, status) VALUES
          (%s, %s, 1, 1, 'new_entity', '{}', 'accepted'), (%s, %s, 1, 1, 'new_entity', '{}', 'pending')""", w, t_old, w, t_pending)
    # job > 30 天（连同对象存储文件）、已读通知 > 90 天
    jid = uuid.uuid4()
    storage.put(f"worlds/{w}/exports/{jid}.json", b"{}")
    su("INSERT INTO job (id, world_id, kind, status, result_key, created_by, created_at) VALUES (%s, %s, 'export', 'done', %s, %s, now() - interval '40 days')",
       jid, w, f"worlds/{w}/exports/{jid}.json", user)
    su("INSERT INTO notification (user_id, kind, title, read_at) VALUES (%s, 'x', 'old-read', now() - interval '100 days'), (%s, 'x', 'old-unread', NULL)", user, user)
    res = await cron.daily()
    assert res["ai_task"] >= 1 and res["job"] >= 1 and res["notification"] >= 1 and res["job_files"] >= 1
    assert su("SELECT count(*) FROM entity WHERE id = %s", old)[0][0] == 0
    assert su("SELECT count(*) FROM entity WHERE id = %s", young)[0][0] == 1
    assert su("SELECT count(*) FROM relation WHERE src = %s", old)[0][0] == 0 and su("SELECT count(*) FROM entity WHERE id = %s", friend)[0][0] == 1
    assert su("SELECT count(*) FROM entity_state WHERE entity_id = %s", old)[0][0] == 0
    assert su("SELECT count(*) FROM event_role WHERE entity_id = %s", old)[0][0] == 0 and su("SELECT count(*) FROM event_role WHERE entity_id = %s", friend)[0][0] == 1
    assert {r[0] for r in su("SELECT id FROM ai_task WHERE world_id = %s", w)} == {t_pending, t_new}
    assert not Path(get_settings().object_store_dir, "worlds", str(w), "exports", f"{jid}.json").exists()
    assert su("SELECT count(*) FROM notification WHERE user_id = %s AND title = 'old-unread'", user)[0][0] == 1
    assert su("SELECT count(*) FROM notification WHERE user_id = %s AND title = 'old-read'", user)[0][0] == 0
    # 定时备份由 cron.scheduled_backup() 按系统设置 backup_schedule 建任务（见 test_round7）


async def test_chapter_revision_pruning(admin):
    w = await mkworld(admin, "cron-修订", encrypt=False)
    s = Seed(await uid(admin), w)
    book = await s.book("B")
    ch = await s.chapter(book, 1, 100)
    su("""INSERT INTO chapter_revision (world_id, chapter_id, version, body_plain, created_at)
          SELECT %s, %s, g, 'x', now() - interval '3 days' + g * interval '1 minute' FROM generate_series(1, 205) g""", w, ch)
    su("""INSERT INTO chapter_revision (world_id, chapter_id, version, body_plain, created_at)
          VALUES (%s, %s, 300, 'old', now() - interval '400 days'), (%s, %s, 301, 'old', now() - interval '400 days' + interval '1 minute')""", w, ch, w, ch)
    res = await cron.daily()
    assert res["chapter_revision"] >= 5
    vs = [r[0] for r in su("SELECT version FROM chapter_revision WHERE chapter_id = %s ORDER BY version", ch)]
    # 最近 200 版 = 版本号最大的 200 个（301、300 和 8..205）；其余的只留"每天最后一版且在 1 年内"的，1..7 都不是
    assert len(vs) == 200 and 301 in vs and 300 in vs and 205 in vs and 8 in vs
    assert 1 not in vs and 7 not in vs


async def test_monthly_partitions_and_audit(admin):
    su("CREATE TABLE IF NOT EXISTS history_2020_01 PARTITION OF history FOR VALUES FROM ('2020-01-01') TO ('2020-02-01')")
    su("ALTER TABLE history_2020_01 OWNER TO novel_owner")
    su("INSERT INTO audit_log (action, at) VALUES ('test.old_entry', now() - interval '400 days'), ('test.new_entry', now())")
    res = await cron.monthly()
    assert "history_2020_01" in res["history_dropped"]
    assert (await cron.daily())["audit_log"] >= 1        # 审计保留天数由系统设置 audit_retention_days 决定（默认 365）
    assert su("SELECT to_regclass('public.history_2020_01')")[0][0] is None
    assert su("SELECT count(*) FROM audit_log WHERE action = 'test.new_entry'")[0][0] >= 1
    assert su("SELECT count(*) FROM audit_log WHERE action = 'test.old_entry'")[0][0] == 0
    # 未来分区仍在
    assert su("SELECT count(*) FROM pg_inherits WHERE inhparent = 'public.history'::regclass")[0][0] >= 12


async def test_backup_without_pg_dump_marks_failed(admin, monkeypatch):
    monkeypatch.setattr(backup.shutil, "which", lambda name: None)
    jid = uuid.uuid4()
    su("INSERT INTO job (id, kind) VALUES (%s, 'backup')", jid)
    await cron.run_queued_jobs()
    j = await jobrow(jid)
    assert j["status"] == "failed" and "pg_dump not found" in j["error"]
    assert su("SELECT count(*) FROM notification WHERE kind = 'backup_failed'")[0][0] >= 1


async def test_admin_cli_and_metrics(admin):
    victim = await make_user(admin, "cli_victim")
    pw = await admin_cli.reset_password("cli_victim")
    assert pw and (await victim.get("/worlds")).status_code == 401            # 会话已注销
    c = new_client()
    r = await c.post("/auth/login", json={"username": "cli_victim", "password": pw})
    assert r.status_code == 200
    assert await admin_cli.reset_password("nobody-here") is None

    su("INSERT INTO login_attempt (key, success) VALUES ('ip:7.7.7.7', false)")
    r = await admin.get("/metrics")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/plain")
    t = r.text
    assert 'novelgraph_task_queue_length{status="queued"}' in t and "novelgraph_suggestions_pending " in t
    n = int([ln for ln in t.splitlines() if ln.startswith("novelgraph_login_failures_5m ")][0].split()[1])
    assert n >= 1
    # 非回环地址、没有令牌、不是管理员：拒绝
    bad = new_client()
    r = await bad.get("/metrics", headers={"X-Forwarded-For": "8.8.8.8"})
    assert r.status_code == 403


async def test_run_once_all_groups(admin):
    out = await cron.run_once(all_groups=True)
    assert set(out) == {"reclaimed", "purge", "accounts", "backup_scheduled", "jobs", "hourly", "daily", "monthly"}
