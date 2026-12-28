"""第 7 轮复审整改（G1–G10）、系统设置生效、恢复任务。数据库部分对应 sql/010_round7.sql。"""
from __future__ import annotations

import base64
import json
import os
import re
import uuid
from datetime import datetime
from pathlib import Path

import httpx
import psycopg
import pytest
from sqlalchemy.exc import DBAPIError

from analysis_helpers import Seed, mkworld, su, uid
from conftest import DBN, HOST, SUPER, make_user, new_client
from test_dom_common import setup_world

from app import db, storage, sysconf
from app.config import get_settings
from app.security import sha256_hex
from ops import backup, cron, restore

APP = Path(__file__).resolve().parent.parent / "app"


def owner_sql(q: str, *args):
    """以 novel_owner 身份（绕过 job_guard、RLS）直连测试库。"""
    with psycopg.connect(f"postgresql://{SUPER}@{HOST}/{DBN}", autocommit=True) as c:
        c.execute("SET ROLE novel_owner")
        cur = c.execute(q, args or None)
        return cur.fetchall() if cur.description else None


async def as_user(user, q: str, **p):
    async with db.tx("app", user) as c:
        return await db.rows(c, q, **p)


async def sqlstate(coro) -> str:
    with pytest.raises(DBAPIError) as e:
        await coro
    return getattr(e.value.orig, "sqlstate", "")


async def set_settings(admin, **kv):
    r = await admin.put("/admin/settings", json=kv)
    assert r.status_code == 200, r.text


def b64(n: int) -> str:
    return base64.b64encode(os.urandom(n)).decode()


# ---------------- G1 ----------------
async def test_g1_cancel_rotation_clears_new_version_history(admin):
    w = await mkworld(admin, "r7-g1", encrypt=True)
    u = await uid(admin)
    assert (await admin.post(f"/worlds/{w}/rotation/begin")).json()["to_version"] == 2
    await as_user(u, "INSERT INTO ai_conversation (id, world_id, user_id, cipher, nonce, key_version) VALUES (:i, :w, :u, :c, :n, 2)",
                  i=uuid.uuid4(), w=w, u=u, c=os.urandom(30), n=os.urandom(12))
    assert su("SELECT count(*) FROM ai_conversation WHERE world_id = %s", w)[0][0] == 1
    assert (await admin.post(f"/worlds/{w}/rotation/cancel")).status_code == 200
    assert su("SELECT count(*) FROM ai_conversation WHERE world_id = %s", w)[0][0] == 0


# ---------------- G2 ----------------
async def test_g2_job_created_at_is_wall_clock(admin):
    u = await uid(admin)
    async with db.tx("app", u) as c:
        await db.execute(c, "SELECT pg_sleep(1.2)")
        r = await db.one(c, """INSERT INTO job (id, kind, created_by) VALUES (:i, 'import', :u)
                               RETURNING created_at > now() + interval '1 second' AS later""", i=uuid.uuid4(), u=u)
    assert r["later"] is True


# ---------------- G3 + G10 ----------------
async def test_g3_pending_purge_blocks_owner_removal_and_demotion(admin):
    s = await setup_world(admin, "r7g3")
    p, ow, ed = s["p"], s["owner"], s["editor"]
    edid = await uid(ed)
    assert (await ow.put(f"{p}/members/{edid}", json={"role": "owner"})).status_code == 200
    jid = (await ow.post(f"{p}/purge")).json()["job_id"]
    # G10：每位 owner（含发起人）只收到一条 purge_requested
    me = await uid(ow)
    for who in (me, edid):
        assert su("SELECT count(*) FROM notification WHERE user_id = %s AND world_id = %s AND kind = 'purge_requested'", who, s["w"])[0][0] == 1
    assert (await ow.delete(f"{p}/members/{edid}")).status_code == 409
    assert (await ow.put(f"{p}/members/{edid}", json={"role": "editor"})).status_code == 409
    assert (await ed.post(f"{p}/purge/{jid}/cancel")).status_code == 200
    assert (await ow.put(f"{p}/members/{edid}", json={"role": "editor"})).status_code == 200
    # 移除成员会通知被移除者
    assert (await ow.delete(f"{p}/members/{edid}")).status_code == 200
    assert su("SELECT count(*) FROM notification WHERE user_id = %s AND kind = 'member_removed'", edid)[0][0] == 1


# ---------------- G4 ----------------
async def test_g4_invitation_requires_creator_still_owner(admin):
    s = await setup_world(admin, "r7g4")
    p, ow, ed, st = s["p"], s["owner"], s["editor"], s["stranger"]
    edid = await uid(ed)
    assert (await ow.put(f"{p}/members/{edid}", json={"role": "owner"})).status_code == 200
    tok = (await ed.post(f"{p}/invitations", json={"role": "editor"})).json()["token"]
    async with db.tx("auth") as c:
        assert await db.scalar(c, "SELECT invitation_valid(:t)", t=sha256_hex(tok)) is True
    assert (await ow.put(f"{p}/members/{edid}", json={"role": "viewer"})).status_code == 200      # 创建者不再是 owner
    async with db.tx("auth") as c:
        assert await db.scalar(c, "SELECT invitation_valid(:t)", t=sha256_hex(tok)) is False
    assert (await st.post(f"/invite/{tok}/accept")).status_code == 410
    # 被移除时他创建的未用邀请被撤销
    s2 = await setup_world(admin, "r7g4b")
    ed2 = s2["editor"]
    id2 = await uid(ed2)
    assert (await s2["owner"].put(f"{s2['p']}/members/{id2}", json={"role": "owner"})).status_code == 200
    await ed2.post(f"{s2['p']}/invitations", json={"role": "viewer"})
    assert (await s2["owner"].delete(f"{s2['p']}/members/{id2}")).status_code == 200
    assert su("SELECT count(*) FROM invitation WHERE created_by = %s AND revoked_at IS NULL AND world_id = %s", id2, s2["w"])[0][0] == 0


# ---------------- G5 ----------------
async def test_g5_register_consumes_invitation_and_returns_world(admin):
    w = await mkworld(admin, "r7-g5")
    tok = (await admin.post(f"/worlds/{w}/invitations", json={"role": "viewer"})).json()["token"]
    c = new_client()
    r = await c.post("/auth/register", json={"invite_token": tok, "username": "r7_newbie", "password": "r7-newbie-pass-1"})
    assert r.status_code == 200, r.text
    assert r.json()["world_id"] == str(w)
    assert su("SELECT role FROM world_member WHERE world_id = %s AND user_id = %s", w, r.json()["user"]["id"])[0][0] == "viewer"
    assert su("SELECT used_at IS NOT NULL FROM invitation WHERE token_hash = %s", sha256_hex(tok))[0][0] is True
    r2 = await new_client().post("/auth/register", json={"invite_token": tok, "username": "r7_newbie2", "password": "r7-newbie-pass-1"})
    assert r2.status_code == 410
    assert su("SELECT count(*) FROM app_user WHERE username = 'r7_newbie2'")[0][0] == 0


# ---------------- G6 ----------------
async def test_g6_failure_branches_are_guarded_and_storage_marked(admin):
    w = await mkworld(admin, "r7-g6")
    u = await uid(admin)
    # 已完成的导出任务被当成清除任务传入：状态不能被改成 failed
    ex = uuid.uuid4()
    owner_sql("INSERT INTO job (id, world_id, kind, status, created_by) VALUES (%s, %s, 'export', 'done', %s)", ex, w, u)
    async with db.tx("cron") as c:
        await c.exec_driver_sql("CALL purge_world(%s, %s)", (w, ex))
    assert su("SELECT status FROM job WHERE id = %s", ex)[0][0] == "done"
    dn = uuid.uuid4()
    owner_sql("INSERT INTO job (id, kind, status, params, created_by, created_at) VALUES (%s, 'delete_account', 'done', %s, %s, now() - interval '2 days')",
              dn, json.dumps({"user_id": str(u)}), u)
    async with db.tx("cron") as c:
        await c.exec_driver_sql("CALL anonymize_user(%s, %s)", (u, dn))
    assert su("SELECT status FROM job WHERE id = %s", dn)[0][0] == "done"
    assert su("SELECT disabled FROM app_user WHERE id = %s", u)[0][0] is False
    # 清除成功后记下"对象存储待清理"，cron 补删
    w2 = await mkworld(admin, "r7-g6b")
    j = uuid.uuid4()
    owner_sql("INSERT INTO job (id, world_id, kind, created_by, created_at) VALUES (%s, %s, 'purge_world', %s, now() - interval '30 hours')", j, w2, u)
    storage.put(f"worlds/{w2}/exports/z.zip", b"x")
    async with db.tx("cron", extra={"app.user_id": str(u)}) as c:
        await c.exec_driver_sql("CALL purge_world(%s, %s)", (w2, j))
    assert su("SELECT params->>'storage_pending' FROM job WHERE id = %s", j)[0][0] == "true"
    assert storage.exists(f"worlds/{w2}/exports/z.zip")          # 模拟 CALL 与删除之间崩溃
    assert await cron.sweep_pending_storage() >= 1
    assert not storage.exists(f"worlds/{w2}/exports/z.zip")
    assert su("SELECT params->'storage_pending' IS NULL FROM job WHERE id = %s", j)[0][0] is True


# ---------------- G7 ----------------
def test_g7_web_process_never_uses_cron_connection():
    hits = [str(f) for f in APP.rglob("*.py") if re.search(r"tx\(\s*[\"']cron[\"']", f.read_text(encoding="utf-8"))]
    assert hits == []


async def test_g7_job_progress_rules(admin):
    s = await setup_world(admin, "r7g7")
    w, ed, vw = s["w"], await uid(s["editor"]), await uid(s["viewer"])
    j = uuid.uuid4()
    await as_user(ed, "INSERT INTO job (id, world_id, kind, created_by) VALUES (:i, :w, 'export', :u)", i=j, w=w, u=ed)

    async def prog(user, *a):
        async with db.tx("app", user) as c:
            return await db.scalar(c, f"SELECT job_progress(CAST(:j AS uuid), {a[0]})", j=j)

    assert await prog(ed, "'done', 'worlds/x/a'") is False                       # queued → done 不合法
    assert await sqlstate(prog(vw, "'running'")) == "42501"                      # 不是创建者
    assert await prog(ed, "'running'") is True
    assert await prog(ed, "'running'") is False                                  # 重复领取
    assert await sqlstate(prog(ed, "'done', 'worlds/other/a'")) == "22023"       # 前缀不对
    assert await sqlstate(prog(ed, f"'done', 'worlds/{w}/../x'")) == "22023"
    assert await sqlstate(prog(ed, "'cancelled'")) == "22023"
    assert await prog(ed, f"'done', 'worlds/{w}/exports/a.zip', 5") is True
    row = su("SELECT status, result_key, size_bytes FROM job WHERE id = %s", j)[0]
    assert row == ("done", f"worlds/{w}/exports/a.zip", 5)
    assert await prog(ed, "'failed'") is False                                   # done 之后不能再改
    # 非 import/export 任务不能经此函数改
    other = uuid.uuid4()
    await as_user(ed, "INSERT INTO job (id, kind, params, created_by) VALUES (:i, 'delete_account', CAST(:p AS jsonb), :u)", i=other, p={"user_id": str(ed)}, u=ed)
    async with db.tx("app", ed) as c:
        assert await sqlstate(db.scalar(c, "SELECT job_progress(:j, 'running')", j=other)) == "42501"


async def test_g7_import_mark_claim_once(admin):
    w = await mkworld(admin, "r7-mark")
    u = await uid(admin)
    j = uuid.uuid4()
    owner_sql("INSERT INTO job (id, world_id, kind, status, created_by) VALUES (%s, %s, 'import', 'done', %s)", j, w, u)

    async def mark(op, res=None):
        async with db.tx("app", u) as c:
            return await db.scalar(c, "SELECT job_import_mark(:j, :o, CAST(:r AS jsonb))", j=j, o=op, r=res)
    assert await mark("claim") is True and await mark("claim") is False
    assert await mark("release") is True and await mark("claim") is True
    assert await mark("finish", {"created": 1}) is True and await mark("claim") is False
    assert su("SELECT params->'committed'->>'created' FROM job WHERE id = %s", j)[0][0] == "1"


async def test_g7_system_setting_function_and_admin_backups(admin):
    s = await setup_world(admin, "r7set")
    ed = await uid(s["editor"])
    async with db.tx("auth", ed) as c:
        assert await sqlstate(db.execute(c, "SELECT set_system_setting('site_name', '\"x\"'::jsonb)")) == "42501"
    a = await uid(admin)
    async with db.tx("auth", a) as c:
        assert await sqlstate(db.execute(c, "SELECT set_system_setting('initialized', 'false'::jsonb)")) == "22023"
    async with db.tx("app", a) as c:
        assert await sqlstate(db.execute(c, "SELECT set_system_setting('site_name', '\"x\"'::jsonb)")) == "42501"      # novel_app 没有执行权限
    await set_settings(admin, site_name="NovelGraph")
    assert su("SELECT count(*) FROM audit_log WHERE action = 'admin.settings_change' AND target = 'site_name'")[0][0] >= 1
    # 备份列表：管理员能读定时备份（没有创建者）
    bid = uuid.uuid4()
    owner_sql("INSERT INTO job (id, kind, status, params) VALUES (%s, 'backup', 'done', '{\"scheduled\": true}')", bid)
    assert str(bid) in [x["id"] if isinstance(x["id"], str) else str(x["id"]) for x in (await admin.get("/admin/backups")).json()]
    assert (await s["editor"].get("/admin/backups")).status_code == 403
    async with db.tx("auth", ed) as c:
        assert (await db.rows(c, "SELECT id FROM job WHERE kind = 'backup'")) == []


# ---------------- G8 ----------------
async def test_g8_last_admin_cannot_be_disabled_or_removed(admin):
    a2 = await admin.post("/admin/users", json={"username": "r7_admin2", "password": "r7-admin2-pass-1", "is_admin": True})
    a2id = a2.json()["id"]
    cron_dsn = f"postgresql://novel_cron:dev_cron@{HOST}/{DBN}"
    with psycopg.connect(cron_dsn) as c:                       # 一个事务里把其他管理员都停用，最后一个再停用会被拒；结束回滚
        c.execute("UPDATE app_user SET disabled = true WHERE is_admin AND NOT disabled AND id <> %s", (a2id,))
        with pytest.raises(psycopg.errors.CheckViolation):
            c.execute("UPDATE app_user SET disabled = true WHERE id = %s", (a2id,))
        c.rollback()
        c.execute("UPDATE app_user SET disabled = true WHERE is_admin AND NOT disabled AND id <> %s", (a2id,))
        with pytest.raises(psycopg.errors.CheckViolation):
            c.execute("UPDATE app_user SET is_admin = false WHERE id = %s", (a2id,))
        c.rollback()
        # 注销：任务标 failed 并通知本人，账号不动
        c.execute("UPDATE app_user SET disabled = true WHERE is_admin AND NOT disabled AND id <> %s", (a2id,))
        j = uuid.uuid4()
        c.execute("INSERT INTO job (id, kind, params, created_by, created_at) VALUES (%s, 'delete_account', %s, %s, now() - interval '2 days')",
                  (j, json.dumps({"user_id": a2id}), a2id))
        c.execute("CALL anonymize_user(%s, %s)", (a2id, j))
        assert c.execute("SELECT status, error FROM job WHERE id = %s", (j,)).fetchone() == ("failed", "last administrator")
        assert c.execute("SELECT disabled FROM app_user WHERE id = %s", (a2id,)).fetchone()[0] is False
        assert c.execute("SELECT count(*) FROM notification WHERE user_id = %s AND kind = 'account_delete_failed'", (a2id,)).fetchone()[0] == 1
        c.rollback()
    # 还有别的管理员时可以停用
    r = await admin.put(f"/admin/users/{a2id}", json={"disabled": True})
    assert r.status_code == 200, r.text


# ---------------- G9 ----------------
async def test_g9_dict_rev_does_not_bump_world_version(admin):
    s = await setup_world(admin, "r7g9")
    p, ow, ed = s["p"], s["owner"], s["editor"]
    before = su("SELECT version, dict_rev FROM world WHERE id = %s", s["w"])[0]
    r = await ed.post(f"{p}/entities", json={"type": "人物", "name": "词典测试"})
    assert r.status_code == 200, r.text
    after = su("SELECT version, dict_rev FROM world WHERE id = %s", s["w"])[0]
    assert after[1] == before[1] + 1 and after[0] == before[0]
    w = (await ow.get(p)).json()
    r = await ow.put(p, json={"name": "改名"}, headers={"If-Match": str(w["version"])})
    assert r.status_code == 200, r.text
    assert su("SELECT version FROM world WHERE id = %s", s["w"])[0][0] == before[0] + 1


# ---------------- 系统设置生效 ----------------
async def test_setting_session_ttl_hours(admin):
    await set_settings(admin, session_ttl_hours=3)
    try:
        await make_user(admin, "r7_ttl")
        h = su("""SELECT extract(epoch FROM (s.expires_at - now())) / 3600 FROM user_session s JOIN app_user u ON u.id = s.user_id
                   WHERE u.username = 'r7_ttl' ORDER BY s.created_at DESC LIMIT 1""")[0][0]
        assert 2.9 < float(h) <= 3.0
    finally:
        await set_settings(admin, session_ttl_hours=12)


async def test_setting_login_lock(admin):
    su("DELETE FROM login_attempt")
    await set_settings(admin, login_lock={"attempts": 2, "minutes": 5})
    try:
        c = new_client()
        for _ in range(2):
            assert (await c.post("/auth/login", json={"username": "nobody-r7", "password": "x" * 12})).status_code == 401
        r = await c.post("/auth/login", json={"username": "nobody-r7", "password": "x" * 12})
        assert r.status_code == 429 and "5 分钟" in r.json()["message"]
    finally:
        await set_settings(admin, login_lock={"attempts": 20, "minutes": 60})
        su("DELETE FROM login_attempt")


async def test_setting_allow_register(admin):
    await set_settings(admin, allow_register=True)
    try:
        r = await new_client().post("/auth/register", json={"username": "r7_open", "password": "r7-open-pass-12"})
        assert r.status_code == 200 and r.json()["world_id"] is None
    finally:
        await set_settings(admin, allow_register=False)
    r = await new_client().post("/auth/register", json={"username": "r7_closed", "password": "r7-open-pass-12"})
    assert r.status_code == 410


async def test_setting_cache_expires_after_60s(admin, monkeypatch):
    await set_settings(admin, session_ttl_hours=12)
    assert await sysconf.get("session_ttl_hours") == 12
    su("UPDATE system_setting SET value = '7' WHERE key = 'session_ttl_hours'")
    assert await sysconf.get("session_ttl_hours") == 12                    # 缓存内
    import time
    real = time.monotonic
    monkeypatch.setattr(time, "monotonic", lambda: real() + 61)
    assert await sysconf.get("session_ttl_hours") == 7
    monkeypatch.undo()
    await set_settings(admin, session_ttl_hours=12)


async def test_setting_audit_retention_days(admin):
    await set_settings(admin, audit_retention_days=30)
    try:
        su("INSERT INTO audit_log (action, at) VALUES ('test.r7_old', now() - interval '40 days'), ('test.r7_new', now() - interval '10 days')")
        sysconf.invalidate()
        await cron.daily()
        assert su("SELECT count(*) FROM audit_log WHERE action = 'test.r7_old'")[0][0] == 0
        assert su("SELECT count(*) FROM audit_log WHERE action = 'test.r7_new'")[0][0] == 1
    finally:
        await set_settings(admin, audit_retention_days=365)


async def test_setting_backup_schedule(admin):
    owner_sql("DELETE FROM job WHERE kind = 'backup'")
    await set_settings(admin, backup_schedule={"enabled": False, "time": "00:00", "retention": 14})
    assert await cron.scheduled_backup() == 0
    await set_settings(admin, backup_schedule={"enabled": True, "time": "00:00", "retention": 14})
    sysconf.invalidate()
    assert await cron.scheduled_backup() == 1
    owner_sql("UPDATE job SET status = 'done' WHERE kind = 'backup'")
    assert await cron.scheduled_backup() == 0                              # 今天已经建过
    # 尚未到点
    owner_sql("DELETE FROM job WHERE kind = 'backup'")
    await set_settings(admin, backup_schedule={"enabled": True, "time": "23:59", "retention": 14})
    assert await cron.scheduled_backup(datetime.now().astimezone().replace(hour=12, minute=0)) == 0
    # 保留天数
    old = uuid.uuid4()
    owner_sql("INSERT INTO job (id, kind, status, created_at) VALUES (%s, 'backup', 'done', now() - interval '20 days')", old)
    assert await cron.prune_backups() >= 1
    assert su("SELECT count(*) FROM job WHERE id = %s", old)[0][0] == 0
    await set_settings(admin, backup_schedule={"enabled": False, "time": "03:00", "retention": 14})
    owner_sql("DELETE FROM job WHERE kind = 'backup'")


async def test_webhook_on_backup_failure(admin, monkeypatch):
    got = []

    def handler(req: httpx.Request) -> httpx.Response:
        got.append((str(req.url), json.loads(req.content)))
        return httpx.Response(200)

    class Fake(httpx.AsyncClient):
        def __init__(self, **kw):
            super().__init__(transport=httpx.MockTransport(handler), **kw)

    def boom(path):
        raise RuntimeError("boom")

    monkeypatch.setattr(backup, "_dump", boom)
    jid = uuid.uuid4()
    owner_sql("INSERT INTO job (id, kind) VALUES (%s, 'backup')", jid)
    await set_settings(admin, webhook_url="")
    sysconf.invalidate()
    assert await backup.process_backup_job(jid) == "failed" and got == []              # 未配置：不发
    await set_settings(admin, webhook_url="http://hook.test/ng")
    jid2 = uuid.uuid4()
    owner_sql("INSERT INTO job (id, kind) VALUES (%s, 'backup')", jid2)
    monkeypatch.setattr(backup.httpx, "AsyncClient", Fake)
    assert await backup.process_backup_job(jid2) == "failed"
    await set_settings(admin, webhook_url="")
    assert got and got[0][0] == "http://hook.test/ng" and got[0][1]["event"] == "backup_failed" and got[0][1]["job_id"] == str(jid2)
    assert "boom" in got[0][1]["error"]


# ---------------- 恢复任务 ----------------
def _mk_backup(key: str = "backups/r7.dump") -> uuid.UUID:
    bid = uuid.uuid4()
    storage.put(key, b"not a real dump")
    owner_sql("INSERT INTO job (id, kind, status, result_key) VALUES (%s, 'backup', 'done', %s)", bid, key)
    return bid


def _mk_restore(bid, target: str) -> uuid.UUID:
    rid = uuid.uuid4()
    owner_sql("INSERT INTO job (id, kind, params) VALUES (%s, 'restore', %s)", rid, json.dumps({"backup_id": str(bid), "target_db": target}))
    return rid


def _db_exists(name: str) -> bool:
    return bool(su("SELECT 1 FROM pg_database WHERE datname = %s", name))


def _drop(name: str) -> None:
    with psycopg.connect(f"postgresql://{SUPER}@{HOST}/postgres", autocommit=True) as c:
        c.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


async def test_restore_without_superuser_url_fails_with_reason(admin):
    assert get_settings().restore_superuser_url == ""
    rid = _mk_restore(_mk_backup(), "ngt_r7_rs0")
    assert await restore.process_restore_job(rid) == "failed"
    row = su("SELECT status, error FROM job WHERE id = %s", rid)[0]
    assert row[0] == "failed" and "RESTORE_SUPERUSER_URL" in row[1]
    assert not _db_exists("ngt_r7_rs0")


async def test_restore_creates_new_db_bootstrap_guard(admin, monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "restore_superuser_url", f"postgresql://{SUPER}@{HOST}/postgres")
    calls = []

    def fake_restore(target_conninfo, dump):          # 本机没有 pg_restore：用空表代替恢复结果，验证其余步骤
        calls.append(dump.read_bytes())
        with psycopg.connect(target_conninfo, autocommit=True) as c:
            c.execute("SET ROLE novel_owner")
            for t in restore.COUNT_TABLES:
                c.execute(f"CREATE TABLE {t} (id int)")
    monkeypatch.setattr(restore, "_pg_restore", fake_restore)
    _drop("ngt_r7_rs1")
    try:
        rid = _mk_restore(_mk_backup(), "ngt_r7_rs1")
        assert await restore.process_restore_job(rid) == "done"
        row = su("SELECT status, params FROM job WHERE id = %s", rid)[0]
        assert row[0] == "done" and row[1]["restored_to"] == "ngt_r7_rs1" and set(row[1]["counts"]) == set(restore.COUNT_TABLES)
        assert _db_exists("ngt_r7_rs1") and calls == [b"not a real dump"]
        # 目标库已存在：拒绝，也不删它
        rid2 = _mk_restore(_mk_backup(), "ngt_r7_rs1")
        assert await restore.process_restore_job(rid2) == "failed"
        assert "已存在" in su("SELECT error FROM job WHERE id = %s", rid2)[0][0] and _db_exists("ngt_r7_rs1")
        # 目标库不能是当前库
        rid3 = _mk_restore(_mk_backup(), DBN)
        assert await restore.process_restore_job(rid3) == "failed"
        assert "当前库" in su("SELECT error FROM job WHERE id = %s", rid3)[0][0]
    finally:
        _drop("ngt_r7_rs1")


async def test_restore_failure_drops_new_db_and_age_needs_identity(admin, monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "restore_superuser_url", f"postgresql://{SUPER}@{HOST}/postgres")
    monkeypatch.setattr(s, "age_identity_file", "")
    _drop("ngt_r7_rs2")
    try:
        rid = _mk_restore(_mk_backup("backups/r7.dump.age"), "ngt_r7_rs2")
        assert await restore.process_restore_job(rid) == "failed"
        assert "AGE_IDENTITY_FILE" in su("SELECT error FROM job WHERE id = %s", rid)[0][0]
        assert not _db_exists("ngt_r7_rs2")                                  # 本任务建的库已删除

        def bad(*a):
            raise restore.RestoreError("pg_restore 失败: x")
        monkeypatch.setattr(restore, "_pg_restore", bad)
        rid = _mk_restore(_mk_backup(), "ngt_r7_rs2")
        assert await restore.process_restore_job(rid) == "failed"
        assert not _db_exists("ngt_r7_rs2")
        # 备份未完成
        rid = _mk_restore(uuid.uuid4(), "ngt_r7_rs2")
        assert await restore.process_restore_job(rid) == "failed"
    finally:
        _drop("ngt_r7_rs2")
