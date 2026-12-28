"""保存章节后同步（7.7）：自动模式白名单与降级、批次、撤销与冲突。"""
import pytest
from psycopg.types.json import Jsonb

from aihelp import claim, make_env, sql, sql1


@pytest.fixture(scope="module")
async def env(admin):
    return await make_env(admin, "sy", sync={"mode": "auto", "threshold": 0.8})


def ver(table, id_):
    return sql1(f"SELECT version FROM {table} WHERE id = %s", id_)


def item(seq, kind, target, conf=0.9, bv=None, ch=0, env=None):
    return {"seq": seq, "kind": kind, "target": target, "confidence": conf, "base_versions": bv or {},
            "evidence": {"chapter_id": env.ch[ch], "paras": [1]} if env else {}}


async def run_sync(env, who, items, *, ch=0, paras=(1,), complete=True, mode=None):
    body = {"changed_paras": list(paras)}
    if mode:
        body["mode"] = mode
    r = await env.clients[who].post(f"/worlds/{env.w}/chapters/{env.ch[ch]}/sync", json=body)
    assert r.status_code == 200, r.text
    tid = r.json()["task_id"]
    t = await claim(env.dev[who], ["sync_chapter"])
    assert t and t["id"] == tid
    r = await env.dev[who].post(f"/worker/tasks/{tid}/suggestions", json={"attempt": t["attempt"], "items": items})
    assert r.status_code == 200, r.text
    if not complete:
        return tid, t, None
    r = await env.dev[who].post(f"/worker/tasks/{tid}/complete", json={"attempt": t["attempt"], "ok": True})
    assert r.status_code == 200, r.text
    return tid, t, r.json()


async def test_sync_endpoint_modes(env):
    ed, w = env.clients["ed"], env.w
    r = await ed.post(f"/worlds/{w}/chapters/{env.ch[0]}/sync", json={"changed_paras": [3, 1, 3]})
    assert r.status_code == 200 and r.json()["mode"] == "auto" and r.json()["deduped"] is False
    tid = r.json()["task_id"]
    assert sql("SELECT kind, priority, payload FROM ai_task WHERE id = %s", tid) == \
        [("sync_chapter", 3, {"chapter_id": env.ch[0], "paras": [1, 3], "mode": "auto"})]
    r = await ed.post(f"/worlds/{w}/chapters/{env.ch[0]}/sync", json={"changed_paras": [1, 3]})
    assert r.json() == {"task_id": tid, "mode": "auto", "deduped": True}
    r = await ed.post(f"/worlds/{w}/chapters/{env.ch[0]}/sync", json={"changed_paras": [1], "mode": "review"})      # 只能更保守
    assert r.json()["mode"] == "review"
    assert (await ed.post(f"/worlds/{w}/chapters/{env.ch[0]}/sync", json={"changed_paras": []})).json()["skipped"] is True
    assert (await env.clients["vw"].post(f"/worlds/{w}/chapters/{env.ch[0]}/sync", json={"changed_paras": [1]})).status_code == 403
    assert (await ed.post(f"/worlds/{w}/chapters/{env.w}/sync", json={"changed_paras": [1]})).status_code == 404
    # viewer 的设备领不到同步任务
    assert await claim(env.dev["vw"], ["sync_chapter"]) is None
    # 世界设为 off：不建任务；设为 review：auto 请求被降为 review
    await env.clients["owner"].put(f"/worlds/{w}/settings", json={"sync": {"mode": "off"}})
    assert (await ed.post(f"/worlds/{w}/chapters/{env.ch[0]}/sync", json={"changed_paras": [9]})).json() == {"task_id": None, "mode": "off", "skipped": True}
    await env.clients["owner"].put(f"/worlds/{w}/settings", json={"sync": {"mode": "review"}})
    assert (await ed.post(f"/worlds/{w}/chapters/{env.ch[0]}/sync", json={"changed_paras": [9], "mode": "auto"})).json()["mode"] == "review"
    await env.clients["owner"].put(f"/worlds/{w}/settings", json={"sync": {"mode": "auto", "threshold": 0.8}})
    sql("UPDATE ai_task SET status = 'cancelled' WHERE world_id = %s", w)


async def test_auto_whitelist_degrade_and_undo(env):
    E, w = env.ent, env.w
    items = [
        item(1, "set_state", {"entity_id": E["沈砚"], "chapter_id": env.ch[0], "attrs": {"境界": "炼气五层"}}, env=env),
        item(2, "set_state", {"entity_id": E["葛老"], "chapter_id": env.ch[0], "attrs": {"存活": False}}, env=env),            # 高风险
        item(3, "new_relation", {"src": E["葛老"], "dst": E["沈砚"], "type": "师徒", "book_id": env.book, "chapters": [1, None]}, conf=0.5, env=env),  # 低置信度
        item(4, "new_entity", {"type": "人物", "name": "老钱"}, conf=0.95, bv={f"entity:{E['葛老']}": ver("entity", E["葛老"]) - 1}, env=env),   # 版本不符
        item(5, "merge", {"keep_id": E["沈砚"], "drop_id": E["葛老"]}, conf=0.99, env=env),                                      # 永远人工
        item(6, "new_event", {"chapter_id": env.ch[0], "title": "初遇", "seq": 1, "roles": [{"entity_id": E["沈砚"], "role": "主角"}]}, env=env),
        item(7, "new_entity", {"type": "人物", "name": "新人"}, env=env),
        item(8, "set_attr", {"entity_id": E["沈砚"], "attrs": {"性格": "沉稳"}}, conf=0.99, env=env),                              # 不在白名单
        item(9, "new_relation", {"src": E["葛老"], "dst": "00000000-0000-0000-0000-000000000000", "type": "师徒"}, env=env),        # 目标不存在
    ]
    tid, t, res = await run_sync(env, "ed", items)
    st = dict(sql("SELECT seq, status FROM ai_suggestion WHERE task_id = %s", tid))
    assert st == {1: "accepted", 2: "pending", 3: "pending", 4: "pending", 5: "pending", 6: "accepted", 7: "accepted", 8: "pending", 9: "pending"}
    assert res["sync"]["applied"] == 3 and res["sync"]["pending"] == 6
    bid = res["sync"]["batch_id"]
    assert sql("SELECT mode, n_changes, created_by::text, chapter_id::text, undone_at FROM sync_batch WHERE id = %s", bid) == \
        [("auto", 3, env.users["ed"], env.ch[0], None)]
    tbls = sorted({x[0] for x in sql("SELECT tbl FROM history WHERE batch_id = %s", bid)})
    assert tbls == ["appearance", "entity", "entity_state", "event", "event_role"]
    assert sql1("SELECT count(*) FROM entity WHERE name = '老钱' AND world_id = %s", w) == 0                       # 降级的没写库
    assert sql1("SELECT count(*) FROM entity_state WHERE entity_id = %s", E["葛老"]) == 0
    assert sql1("SELECT count(*) FROM notification WHERE user_id = %s AND kind = 'sync_review'", env.users["ed"]) == 1
    # 批次列表与详情
    r = await env.clients["vw"].get(f"/worlds/{w}/sync-batches")
    assert [b["id"] for b in r.json()] == [bid] and r.json()[0]["created_by_name"] == "sy_ed"
    r = await env.clients["vw"].get(f"/sync-batches/{bid}")
    assert r.status_code == 200 and len([c for c in r.json()["changes"] if c["op"] == "I"]) == 5   # 另有新实体写 search_tsv 的一条 U
    # 权限：viewer、别的 editor 不能撤；
    assert (await env.clients["vw"].post(f"/worlds/{w}/sync-batches/{bid}/undo")).status_code == 403
    assert (await env.clients["ed2"].post(f"/worlds/{w}/sync-batches/{bid}/undo")).status_code == 403
    # 之后有人手动改了新建的实体 → 冲突 409，整批不动
    sql("UPDATE entity SET summary = '手改' WHERE name = '新人' AND world_id = %s", w)
    r = await env.clients["ed"].post(f"/worlds/{w}/sync-batches/{bid}/undo")
    assert r.status_code == 409 and r.json()["code"] == "undo_conflict"
    cf = r.json()["details"]["conflicts"]
    assert [(c["tbl"], c["reason"]) for c in cf] == [("entity", "modified")]
    assert sql1("SELECT count(*) FROM entity_state WHERE entity_id = %s AND deleted_at IS NULL", E["沈砚"]) == 1
    assert sql1("SELECT undone_at FROM sync_batch WHERE id = %s", bid) is None
    # force：其余撤销，冲突项跳过
    r = await env.clients["ed"].post(f"/worlds/{w}/sync-batches/{bid}/undo", params={"force": "true"})
    assert r.status_code == 200, r.text
    assert r.json()["undone"] == 4 and [c["tbl"] for c in r.json()["skipped"]] == ["entity"]
    assert sql1("SELECT deleted_at IS NOT NULL FROM entity_state WHERE entity_id = %s", E["沈砚"]) is True
    assert sql1("SELECT deleted_at IS NOT NULL FROM event WHERE title = '初遇'") is True
    assert sql1("SELECT deleted_at IS NULL FROM entity WHERE name = '新人'") is True
    assert sql1("SELECT undone_at IS NOT NULL FROM sync_batch WHERE id = %s", bid) is True
    assert (await env.clients["ed"].post(f"/worlds/{w}/sync-batches/{bid}/undo")).status_code == 409        # 不能重复撤销
    sql("UPDATE entity SET deleted_at = now() WHERE name = '新人' AND world_id = %s", w)


async def test_undo_restores_old_values_owner_can_undo(env):
    E, w = env.ent, env.w
    sql("INSERT INTO entity_state (world_id, entity_id, chapter_id, attrs) VALUES (%s, %s, %s, %s)", w, E["沈砚"], env.ch[1], Jsonb({"境界": "炼气一层"}))
    v0 = sql1("SELECT version FROM entity WHERE id = %s", E["青竹剑"])
    items = [item(1, "set_state", {"entity_id": E["沈砚"], "chapter_id": env.ch[1], "attrs": {"境界": "炼气二层"}}, ch=1, env=env),
             item(2, "set_attr", {"entity_id": E["青竹剑"], "attrs": {"品级": "灵器"}}, ch=1, env=env)]
    tid, t, res = await run_sync(env, "ed", items, ch=1)
    assert res["sync"]["applied"] == 1                                    # set_attr 不在白名单
    bid = res["sync"]["batch_id"]
    assert sql1("SELECT attrs->>'境界' FROM entity_state WHERE entity_id = %s AND chapter_id = %s", E["沈砚"], env.ch[1]) == "炼气二层"
    # owner 撤销 editor 的批次；旧值写回
    r = await env.clients["owner"].post(f"/sync-batches/{bid}/undo")
    assert r.status_code == 200 and r.json()["undone"] == 1, r.text
    assert sql1("SELECT attrs->>'境界' FROM entity_state WHERE entity_id = %s AND chapter_id = %s", E["沈砚"], env.ch[1]) == "炼气一层"
    assert sql1("SELECT version FROM entity WHERE id = %s", E["青竹剑"]) == v0


async def test_viewer_device_cannot_write(env):
    E, w = env.ent, env.w
    items = [item(1, "set_state", {"entity_id": E["葛老"], "chapter_id": env.ch[2], "attrs": {"所在": "x"}}, ch=2, env=env)]
    tid, t, _ = await run_sync(env, "ed", items, ch=2, paras=(7,), complete=False)
    # 设备所属用户在完成前被降为 viewer：完成被拒绝（RLS），建议保持 pending，没有批次
    sql("UPDATE world_member SET role = 'viewer' WHERE world_id = %s AND user_id = %s", w, env.users["ed"])
    try:
        r = await env.dev["ed"].post(f"/worker/tasks/{tid}/complete", json={"attempt": t["attempt"], "ok": True})
        assert r.status_code == 409
        assert (await env.dev["ed"].post(f"/worker/tasks/{tid}/suggestions", json={"attempt": 1, "items": [{**items[0], "seq": 2}]})).status_code == 403
    finally:
        sql("UPDATE world_member SET role = 'editor' WHERE world_id = %s AND user_id = %s", w, env.users["ed"])
    assert sql("SELECT status FROM ai_suggestion WHERE task_id = %s", tid) == [("pending",)]
    assert sql1("SELECT count(*) FROM sync_batch WHERE chapter_id = %s", env.ch[2]) == 0
    assert sql1("SELECT count(*) FROM entity_state WHERE chapter_id = %s", env.ch[2]) == 0
    sql("UPDATE ai_task SET status = 'cancelled' WHERE id = %s", tid)


async def test_review_mode_keeps_everything_pending(env):
    E, w = env.ent, env.w
    items = [item(1, "new_entity", {"type": "人物", "name": "评审用"}, conf=0.99, ch=2, env=env)]
    # 请求时是 auto，完成前世界改成 review：不自动写
    r = await env.clients["ed"].post(f"/worlds/{w}/chapters/{env.ch[2]}/sync", json={"changed_paras": [5]})
    tid = r.json()["task_id"]
    t = await claim(env.dev["ed"], ["sync_chapter"])
    await env.dev["ed"].post(f"/worker/tasks/{tid}/suggestions", json={"attempt": 1, "items": items})
    await env.clients["owner"].put(f"/worlds/{w}/settings", json={"sync": {"mode": "review", "threshold": 0.8}})
    r = await env.dev["ed"].post(f"/worker/tasks/{tid}/complete", json={"attempt": 1, "ok": True})
    assert r.json()["sync"]["applied"] == 0 and r.json()["sync"]["batch_id"] is None
    sid = sql1("SELECT id FROM ai_suggestion WHERE task_id = %s", tid)
    assert sql1("SELECT count(*) FROM entity WHERE name = '评审用'") == 0
    # 人工采纳 → 建 review 批次，可整批撤销
    r = await env.clients["ed"].post(f"/worlds/{w}/ai/suggestions/{sid}/accept")
    assert r.status_code == 200 and r.json()["batch_id"]
    assert sql1("SELECT count(*) FROM entity WHERE name = '评审用'") == 1
    r = await env.clients["ed"].post(f"/worlds/{w}/sync-batches/{r.json()['batch_id']}/undo")
    assert r.status_code == 200 and r.json()["undone"] >= 1
    assert sql1("SELECT deleted_at IS NOT NULL FROM entity WHERE name = '评审用'") is True
