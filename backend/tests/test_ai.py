"""App 侧 AI 接口：任务队列、建议审核与采纳、设备在线、问答历史。"""
import base64
import uuid

import pytest
from psycopg.types.json import Jsonb

from aihelp import add_entity, add_suggestion, add_task, make_env, sql, sql1
from app.services.apply import auto_allowed, high_risk


@pytest.fixture(scope="module")
async def env(admin):
    return await make_env(admin, "ai")


def ev(env, i=0):
    return {"chapter_id": env.ch[i], "paras": [0]}


def ver(table, id_):
    return sql1(f"SELECT version FROM {table} WHERE id = %s", id_)


# ---------------- 纯函数 ----------------
def test_high_risk_table():
    st = {"realm_order": ["炼气", "筑基", "结丹"]}
    assert high_risk("set_state", {"attrs": {"存活": False}}, st)
    assert high_risk("set_state", {"attrs": {"状态": "玄龟甲损毁"}}, st)
    assert high_risk("set_state", {"attrs": {"境界": "炼气九层"}, "before": {"境界": "筑基初期"}}, st)
    assert not high_risk("set_state", {"attrs": {"境界": "筑基初期"}, "before": {"境界": "炼气九层"}}, st)
    assert not high_risk("set_state", {"attrs": {"所在": "落枫坊市", "存活": True}}, st)
    for k in ("end_relation", "delete_relation", "merge", "rename", "destroy"):
        assert high_risk(k, {}, st)
    for k in ("new_entity", "new_relation", "new_event", "map_stop", "summary", "warning"):
        assert not high_risk(k, {}, st)
    s = {"sync": {"threshold": 0.8}}
    assert auto_allowed("new_relation", {}, 0.8, s) and not auto_allowed("new_relation", {}, 0.79, s)
    assert not auto_allowed("set_attr", {}, 0.99, s) and not auto_allowed("merge", {}, 0.99, s) and not auto_allowed("new_event", {}, None, s)
    assert not auto_allowed("new_event", {}, 0.99, {"sync": {"scope": ["state"]}})


# ---------------- 任务 ----------------
async def test_reserve_and_submit(env):
    a = (await env.clients["vw"].post(f"/worlds/{env.w}/ai/tasks/reserve")).json()["task_id"]
    b = (await env.clients["ed"].post(f"/worlds/{env.w}/ai/tasks/reserve")).json()["task_id"]
    assert b > a
    ed, vw = env.clients["ed"], env.clients["vw"]
    r = await vw.post(f"/worlds/{env.w}/ai/tasks", json={"kind": "classify", "payload": {}})
    assert r.status_code == 403
    for bad in ("ask", "search_body", "nope"):
        assert (await ed.post(f"/worlds/{env.w}/ai/tasks", json={"kind": bad})).status_code == 422
    r = await ed.post(f"/worlds/{env.w}/ai/tasks", json={"kind": "extract_relations", "payload": {"chapter_id": env.ch[0]},
                                                         "dedup_key": "extract:ch1:h1"})
    t1 = r.json()
    assert r.status_code == 200 and t1["deduped"] is False
    r = await ed.post(f"/worlds/{env.w}/ai/tasks", json={"kind": "extract_relations", "payload": {}, "dedup_key": "extract:ch1:h1"})
    assert r.json() == {"id": t1["id"], "deduped": True}
    assert sql("SELECT priority, status, created_by::text FROM ai_task WHERE id = %s", t1["id"]) == [(9, "queued", env.users["ed"])]
    r = await ed.get(f"/worlds/{env.w}/ai/tasks", params={"kind": "extract_relations", "status": "queued"})
    assert [x["id"] for x in r.json()] == [t1["id"]]
    r = await vw.get(f"/worlds/{env.w}/ai/tasks")
    assert t1["id"] in [x["id"] for x in r.json()]
    # 取消 → 重试
    assert (await ed.post(f"/worlds/{env.w}/ai/tasks/{t1['id']}/cancel")).status_code == 200
    assert (await ed.post(f"/worlds/{env.w}/ai/tasks/{t1['id']}/cancel")).status_code == 409
    assert (await vw.post(f"/worlds/{env.w}/ai/tasks/{t1['id']}/retry")).status_code == 403
    assert (await ed.post(f"/worlds/{env.w}/ai/tasks/{t1['id']}/retry")).status_code == 200
    assert sql1("SELECT status FROM ai_task WHERE id = %s", t1["id"]) == "queued"
    assert (await ed.post(f"/worlds/{env.w}/ai/tasks/{t1['id']}/retry")).status_code == 409
    assert (await ed.post(f"/worlds/{env.w}/ai/tasks/999999999/cancel")).status_code == 404
    # 别人的问答任务看不到
    ask = add_task(env.w, "ask", env.users["vw"], {"cipher": "zz"})
    assert ask not in [x["id"] for x in (await ed.get(f"/worlds/{env.w}/ai/tasks")).json()]
    mine = (await vw.get(f"/worlds/{env.w}/ai/tasks", params={"kind": "ask"})).json()
    assert [x["id"] for x in mine] == [ask] and "cipher" not in mine[0]["payload"]
    sql("UPDATE ai_task SET status = 'cancelled' WHERE world_id = %s", env.w)


# ---------------- 建议：列表与采纳 ----------------
async def test_list_suggestions_high_risk(env):
    t = add_task(env.w, "extract_entities", env.users["ed"], {"chapter_id": env.ch[0]}, status="done")
    s1 = add_suggestion(env.w, t, "merge", {"keep_id": env.ent["沈砚"], "drop_id": env.ent["葛老"]}, seq=1)
    s2 = add_suggestion(env.w, t, "new_entity", {"type": "人物", "name": "x"}, seq=2, ev=ev(env, 1))
    r = await env.clients["vw"].get(f"/worlds/{env.w}/ai/suggestions", params={"task": t})
    assert {x["id"]: x["high_risk"] for x in r.json()} == {s1: True, s2: False}
    r = await env.clients["vw"].get(f"/worlds/{env.w}/ai/suggestions", params={"task": t, "chapter": env.ch[1], "kind": "new_entity"})
    assert [x["id"] for x in r.json()] == [s2]
    # viewer 不能采纳、拒绝
    assert (await env.clients["vw"].post(f"/worlds/{env.w}/ai/suggestions/{s2}/accept")).status_code == 403
    assert (await env.clients["ed"].post(f"/worlds/{env.w}/ai/suggestions/{s2}/reject")).status_code == 200
    assert (await env.clients["ed"].post(f"/worlds/{env.w}/ai/suggestions/{s2}/accept")).status_code == 409   # 已处理
    r = await env.clients["ed"].post(f"/worlds/{env.w}/ai/suggestions/reject", json={"ids": [s1]})
    assert r.json() == {"rejected": 1}
    assert (await env.clients["ed"].post(f"/worlds/{env.w}/ai/suggestions/987654/accept")).status_code == 404


async def acc(env, kind, target, *, bv=None, i=0, role="ed", conf=0.9):
    t = add_task(env.w, "extract_entities", env.users["ed"], {"chapter_id": env.ch[i]}, status="done")
    sid = add_suggestion(env.w, t, kind, target, bv=bv, ev=ev(env, i), conf=conf)
    r = await env.clients[role].post(f"/worlds/{env.w}/ai/suggestions/{sid}/accept")
    return r, sid


async def test_accept_kinds(env):
    E = env.ent
    # new_entity（标签、出场登记）
    r, sid = await acc(env, "new_entity", {"type": "人物", "name": "老钱", "aliases": ["钱掌柜"], "summary": "掌柜", "attrs": {"身份": "掌柜"}, "tags": ["商人"]})
    assert r.status_code == 200, r.text
    assert r.json()["batch_id"]
    row = sql("SELECT tags, aliases, attrs FROM entity WHERE world_id = %s AND name = '老钱'", env.w)[0]
    assert set(row[0]) == {"商人", "AI 新建"} and row[1] == ["钱掌柜"] and row[2] == {"身份": "掌柜"}
    assert sql1("SELECT count(*) FROM appearance a JOIN entity e ON e.id = a.entity_id WHERE e.name = '老钱' AND a.chapters = int4range(1, 2)") == 1
    assert sql1("SELECT status FROM ai_suggestion WHERE id = %s", sid) == "accepted"
    assert sql1("SELECT mode FROM sync_batch WHERE id = %s", r.json()["batch_id"]) == "review"
    r, _ = await acc(env, "new_entity", {"type": "不存在的类型", "name": "y"})
    assert r.status_code == 422
    # set_attr + 乐观锁
    v = ver("entity", E["青竹剑"])
    r, _ = await acc(env, "set_attr", {"entity_id": E["青竹剑"], "attrs": {"品级": "灵器"}}, bv={f"entity:{E['青竹剑']}": v})
    assert r.status_code == 200, r.text
    assert sql1("SELECT attrs->>'品级' FROM entity WHERE id = %s", E["青竹剑"]) == "灵器"
    r, sid = await acc(env, "set_attr", {"entity_id": E["青竹剑"], "attrs": {"品级": "法宝"}}, bv={f"entity:{E['青竹剑']}": v})   # 旧版本
    assert r.status_code == 409 and r.json()["code"] == "version_conflict"
    assert sql1("SELECT status FROM ai_suggestion WHERE id = %s", sid) == "pending"
    assert sql1("SELECT attrs->>'品级' FROM entity WHERE id = %s", E["青竹剑"]) == "灵器"
    # attrs 只能放标量
    r, _ = await acc(env, "set_attr", {"entity_id": E["青竹剑"], "attrs": {"x": {"y": 1}}})
    assert r.status_code == 422
    # set_state
    r, _ = await acc(env, "set_state", {"entity_id": E["沈砚"], "chapter_id": env.ch[1], "attrs": {"境界": "炼气六层", "所在": "落枫坊市"}}, i=1)
    assert r.status_code == 200, r.text
    assert sql1("SELECT attrs->>'境界' FROM entity_state WHERE entity_id = %s AND chapter_id = %s", E["沈砚"], env.ch[1]) == "炼气六层"
    r, _ = await acc(env, "set_state", {"entity_id": E["沈砚"], "chapter_id": env.ch[1], "attrs": {"持有": "青竹剑"}}, i=1)
    assert sql1("SELECT attrs FROM entity_state WHERE entity_id = %s AND chapter_id = %s", E["沈砚"], env.ch[1]) == \
        {"境界": "炼气六层", "所在": "落枫坊市", "持有": "青竹剑"}
    # 关系：新建（重复建议幂等）→ 结束 → 删除
    rel = {"src": E["葛老"], "dst": E["沈砚"], "type": "师徒", "book_id": env.book, "chapters": [1, None]}
    r, _ = await acc(env, "new_relation", rel)
    assert r.status_code == 200, r.text
    rid = sql1("SELECT id FROM relation WHERE world_id = %s AND type = '师徒' AND deleted_at IS NULL", env.w)
    r, _ = await acc(env, "new_relation", rel)
    assert r.json().get("noop") is True and sql1("SELECT count(*) FROM relation WHERE world_id = %s", env.w) == 1
    r, _ = await acc(env, "new_relation", {**rel, "type": "没有这种关系"})
    assert r.status_code == 422
    r, _ = await acc(env, "end_relation", {"relation_id": str(rid), "end_chapter": 3}, bv={f"relation:{rid}": ver("relation", rid)})
    assert r.status_code == 200, r.text
    assert sql1("SELECT chapters::text FROM relation WHERE id = %s", rid) == "[1,3)"
    r, _ = await acc(env, "delete_relation", {"relation_id": str(rid)})
    assert r.status_code == 200
    assert sql1("SELECT deleted_at IS NOT NULL FROM relation WHERE id = %s", rid) is True
    # new_event
    r, _ = await acc(env, "new_event", {"chapter_id": env.ch[2], "title": "拜师", "seq": 1, "location_id": E["落枫坊市"],
                                        "roles": [{"entity_id": E["沈砚"], "role": "主角"}]}, i=2)
    assert r.status_code == 200, r.text
    assert sql("SELECT e.title, r.role FROM event e JOIN event_role r ON r.event_id = e.id WHERE e.world_id = %s", env.w) == [("拜师", "主角")]
    # map_stop：路线逐站追加
    layer = str(uuid.uuid4())
    sql("INSERT INTO map_layer (id, world_id, name, image_key, width, height) VALUES (%s, %s, '人界', 'k', 100, 100)", layer, env.w)
    p2 = add_entity(env.w, "青云山", "地点")
    for place, xy in ((E["落枫坊市"], [100, 200]), (p2, [300, 400])):
        sql("INSERT INTO map_feature (id, world_id, layer_id, entity_id, kind, coords) VALUES (gen_random_uuid(), %s, %s, %s, 'point', %s)",
            env.w, layer, place, Jsonb(xy))
    for place, no in ((E["落枫坊市"], 1), (p2, 2)):
        r, _ = await acc(env, "map_stop", {"layer_id": layer, "traveler_id": E["沈砚"], "place_id": place, "chapter_no": no, "book_id": env.book})
        assert r.status_code == 200, r.text
    assert sql("SELECT coords, chapters::text FROM map_feature WHERE kind = 'polyline' AND world_id = %s", env.w) == [([[100, 200], [300, 400]], "[1,3)")]
    # destroy → 状态=损毁
    r, _ = await acc(env, "destroy", {"entity_id": E["青竹剑"], "chapter_id": env.ch[2]}, i=2)
    assert r.status_code == 200
    assert sql1("SELECT attrs->>'状态' FROM entity_state WHERE entity_id = %s", E["青竹剑"]) == "损毁"
    # rename
    r, _ = await acc(env, "rename", {"entity_id": E["青竹剑"], "name": "青竹剑·改", "aliases": ["竹剑"]})
    assert sql("SELECT name, aliases FROM entity WHERE id = %s", E["青竹剑"]) == [("青竹剑·改", ["竹剑"])]
    # merge：关系、状态改指向，被合并者软删除，别名并入
    k, d = add_entity(env.w, "钱老板"), add_entity(env.w, "钱掌柜", aliases=["老钱头"])
    sql("INSERT INTO relation (id, world_id, src, dst, type) VALUES (gen_random_uuid(), %s, %s, %s, '朋友')", env.w, d, E["沈砚"])
    sql("INSERT INTO entity_state (world_id, entity_id, chapter_id, attrs) VALUES (%s, %s, %s, %s)", env.w, d, env.ch[0], Jsonb({"所在": "x"}))
    r, _ = await acc(env, "merge", {"keep_id": k, "drop_id": d})
    assert r.status_code == 200, r.text
    assert sql("SELECT deleted_at IS NOT NULL FROM entity WHERE id = %s", d) == [(True,)]
    assert set(sql1("SELECT aliases FROM entity WHERE id = %s", k)) == {"钱掌柜", "老钱头"}
    assert sql1("SELECT count(*) FROM relation WHERE src = %s AND deleted_at IS NULL", k) == 1
    assert sql1("SELECT count(*) FROM entity_state WHERE entity_id = %s", k) == 1
    # summary：nonce ‖ cipher 写入 chapter.summary_cipher
    sql("UPDATE chapter SET key_version = 1 WHERE id = %s", env.ch[2])
    nonce, ct = b"n" * 12, b"cipher-bytes"
    r, _ = await acc(env, "summary", {"chapter_id": env.ch[2], "cipher": base64.b64encode(ct).decode(), "nonce": base64.b64encode(nonce).decode(),
                                      "key_version": 1}, i=2)
    assert r.status_code == 200, r.text
    assert bytes(sql1("SELECT summary_cipher FROM chapter WHERE id = %s", env.ch[2])) == nonce + ct
    r, _ = await acc(env, "summary", {"chapter_id": env.ch[2], "cipher": "AA==", "nonce": "AA==", "key_version": 7}, i=2)
    assert r.status_code == 409
    # warning 不写库
    before = sql1("SELECT count(*) FROM history WHERE world_id = %s", env.w)
    r, sid = await acc(env, "warning", {"category": "soft_conflict", "subject_ids": [], "cipher": "AA==", "nonce": "AA==", "key_version": 1})
    assert r.status_code == 200 and r.json()["changed"] == []
    assert sql1("SELECT count(*) FROM history WHERE world_id = %s", env.w) == before


async def test_accept_many_mixed_and_batch(env):
    E = env.ent
    t = add_task(env.w, "extract_entities", env.users["ed"], {"chapter_id": env.ch[0]}, status="done")
    v = ver("entity", E["葛老"])
    ok1 = add_suggestion(env.w, t, "set_attr", {"entity_id": E["葛老"], "attrs": {"身份": "长老"}}, seq=1, bv={f"entity:{E['葛老']}": v})
    stale = add_suggestion(env.w, t, "set_attr", {"entity_id": E["葛老"], "attrs": {"身份": "错"}}, seq=2, bv={f"entity:{E['葛老']}": v - 1})
    bad = add_suggestion(env.w, t, "new_entity", {"type": "不存在", "name": "q"}, seq=3)
    ok2 = add_suggestion(env.w, t, "new_entity", {"type": "人物", "name": "批量新人"}, seq=4)
    r = await env.clients["ed"].post(f"/worlds/{env.w}/ai/suggestions/accept", json={"ids": [ok1, stale, bad, ok2, 424242]})
    assert r.status_code == 200, r.text
    j = r.json()
    res = {x["id"]: x for x in j["results"]}
    assert res[ok1]["ok"] and res[ok2]["ok"]
    assert res[stale]["code"] == "version_conflict" and res[bad]["code"] == "invalid" and res[424242]["code"] == "not_found"
    assert j["accepted"] == 2 and j["batch_id"]
    assert sql("SELECT mode, n_changes, chapter_id::text FROM sync_batch WHERE id = %s", j["batch_id"]) == [("review", 2, env.ch[0])]
    assert sql1("SELECT count(*) FROM history WHERE batch_id = %s", j["batch_id"]) >= 2      # 采纳产生的 history 带批次号
    assert sql1("SELECT status FROM ai_suggestion WHERE id = %s", stale) == "pending"
    # 批次可撤销
    r = await env.clients["ed"].post(f"/worlds/{env.w}/sync-batches/{j['batch_id']}/undo")
    assert r.status_code == 200, r.text
    assert sql1("SELECT attrs ? '身份' FROM entity WHERE id = %s", E["葛老"]) is False
    assert sql1("SELECT deleted_at IS NOT NULL FROM entity WHERE name = '批量新人'") is True


# ---------------- 设备在线、问答历史 ----------------
async def test_devices_online(env):
    ed = env.clients["ed"]
    sql("UPDATE device_token SET last_seen = now() - interval '5 minutes' WHERE user_id = %s", env.users["ed"])
    r = await ed.get(f"/worlds/{env.w}/ai/devices/online")
    assert r.json()["online"] is False
    sql("UPDATE device_token SET last_seen = now() WHERE id = %s", env.dev_id["ed"])
    r = await ed.get(f"/worlds/{env.w}/ai/devices/online")
    assert r.json()["online"] is True and [d["id"] for d in r.json()["devices"]] == [env.dev_id["ed"]]
    assert (await env.clients["vw"].get(f"/worlds/{env.w}/ai/devices/online")).json()["online"] is False     # 只看自己的设备


async def test_conversations(env):
    cid = str(uuid.uuid4())
    body = {"id": cid, "cipher": base64.b64encode(b"hello").decode(), "nonce": base64.b64encode(b"n" * 12).decode(), "key_version": 1}
    r = await env.clients["ed"].post(f"/worlds/{env.w}/ai/conversations", json=body)
    assert r.status_code == 200 and r.json()["id"] == cid
    r = await env.clients["ed"].post(f"/worlds/{env.w}/ai/conversations", json={**body, "id": str(uuid.uuid4()), "key_version": 9})
    assert r.status_code == 409 and r.json()["code"] == "key_version"                  # 触发器拒绝错误的密钥版本
    r = await env.clients["ed"].post(f"/worlds/{env.w}/ai/conversations", json={**body, "id": str(uuid.uuid4()), "cipher": "!!"})
    assert r.status_code == 422
    r = await env.clients["ed"].get(f"/worlds/{env.w}/ai/conversations")
    assert [(x["id"], base64.b64decode(x["cipher"])) for x in r.json()] == [(cid, b"hello")]
    assert (await env.clients["ed2"].get(f"/worlds/{env.w}/ai/conversations")).json() == []
    assert (await env.clients["ed2"].delete(f"/worlds/{env.w}/ai/conversations/{cid}")).status_code == 404
    assert (await env.clients["ed"].delete(f"/worlds/{env.w}/ai/conversations/{cid}")).status_code == 200
    assert (await env.clients["ed"].get(f"/worlds/{env.w}/ai/conversations")).json() == []
