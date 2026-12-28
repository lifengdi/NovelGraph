"""Worker HTTP 接口：领取、围栏、K15、上下文、召回、向量、导出。"""
import importlib.util
import uuid

import pytest
from psycopg.types.json import Jsonb

from aihelp import add_task, claim, make_device, make_env, sql, sql1, worker_client


@pytest.fixture(scope="module")
async def env(admin):
    return await make_env(admin, "wk")


async def test_me_keypair_keys(env):
    r = await env.dev["ed"].get("/worker/me")
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["username"] == "wk_ed" and j["worlds"][0]["role"] == "editor" and j["worlds"][0]["id"] == env.w
    assert (await env.dev["ed"].get("/worker/keypair")).status_code == 404       # 还没设置加密口令
    r = await env.dev["ed"].get(f"/worker/worlds/{env.w}/keys")
    assert r.status_code == 200 and r.json() == []
    bad = worker_client("ngd_nope")
    assert (await bad.get("/worker/me")).status_code == 401


async def test_claim_fence_and_stale(env):
    r = await env.clients["ed"].post(f"/worlds/{env.w}/ai/tasks", json={"kind": "extract_entities", "payload": {"chapter_id": env.ch[0]}})
    assert r.status_code == 200, r.text
    tid = r.json()["id"]
    dev = env.dev["ed"]
    t = await claim(dev, ["extract_entities"])
    assert t["id"] == tid and t["attempt"] == 1 and t["kind"] == "extract_entities" and t["priority"] == 9
    assert (await dev.post(f"/worker/tasks/{tid}/heartbeat", json={"attempt": 1})).status_code == 200
    item = {"seq": 1, "kind": "new_entity", "target": {"type": "人物", "name": "老钱"}, "confidence": 0.9,
            "evidence": {"chapter_id": env.ch[0], "paras": [1]}}
    r = await dev.post(f"/worker/tasks/{tid}/suggestions", json={"attempt": 1, "items": [item]})
    assert r.json() == {"inserted": 1, "duplicates": 0}
    r = await dev.post(f"/worker/tasks/{tid}/suggestions", json={"attempt": 1, "items": [item]})     # 重复回报幂等
    assert r.json() == {"inserted": 0, "duplicates": 1}
    # 租约过期后被重新领取：attempt 2；旧 attempt 的迟到回报全部被拒绝
    sql("UPDATE ai_task SET lease_until = now() - interval '1 second' WHERE id = %s", tid)
    t2 = await claim(env.dev["ed2"], ["extract_entities"])      # 另一个设备（同世界 editor）接手
    assert t2["id"] == tid and t2["attempt"] == 2
    assert (await dev.post(f"/worker/tasks/{tid}/heartbeat", json={"attempt": 1})).status_code == 409
    assert (await dev.post(f"/worker/tasks/{tid}/suggestions", json={"attempt": 1, "items": [{**item, "seq": 2}]})).status_code == 409
    assert (await dev.post(f"/worker/tasks/{tid}/complete", json={"attempt": 1, "ok": True})).status_code == 409
    assert (await dev.post(f"/worker/tasks/{tid}/yield", json={"attempt": 1})).status_code == 409
    # 新 attempt 回报并完成：旧 attempt 的 pending 建议标 stale
    d2 = env.dev["ed2"]
    r = await d2.post(f"/worker/tasks/{tid}/suggestions", json={"attempt": 2, "items": [item]})
    assert r.json()["inserted"] == 1
    r = await d2.post(f"/worker/tasks/{tid}/complete", json={"attempt": 2, "ok": True})
    assert r.status_code == 200 and r.json()["status"] == "done"
    st = dict(sql("SELECT attempt, status FROM ai_suggestion WHERE task_id = %s", tid))
    assert st == {1: "stale", 2: "pending"}
    assert sql1("SELECT status FROM ai_task WHERE id = %s", tid) == "done"
    # 完成后创建者收到通知
    assert sql1("SELECT count(*) FROM notification WHERE user_id = %s AND kind = 'ai_task_done'", env.users["ed"]) == 1
    # 失败：状态 failed + 失败通知
    t = await env.clients["ed"].post(f"/worlds/{env.w}/ai/tasks", json={"kind": "classify", "payload": {"entity_ids": []}})
    t3 = await claim(d2, ["classify"])
    assert t3["id"] == t.json()["id"]
    r = await d2.post(f"/worker/tasks/{t3['id']}/complete", json={"attempt": 1, "ok": False, "error": "ollama down"})
    assert r.status_code == 200
    assert sql("SELECT status, error FROM ai_task WHERE id = %s", t3["id"]) == [("failed", "ollama down")]
    assert sql1("SELECT count(*) FROM notification WHERE user_id = %s AND kind = 'ai_task_failed'", env.users["ed"]) == 1


async def test_yield_keeps_attempts(env):
    tid = add_task(env.w, "dedup", env.users["ed"], {"entity_ids": []})
    t = await claim(env.dev["ed"], ["dedup"])
    assert t["id"] == tid and t["attempt"] == 1
    assert (await env.dev["ed"].post(f"/worker/tasks/{tid}/yield", json={"attempt": 1})).status_code == 200
    assert sql("SELECT status, attempts FROM ai_task WHERE id = %s", tid) == [("queued", 0)]
    t = await claim(env.dev["ed"], ["dedup"])
    assert t["attempt"] == 1
    sql("UPDATE ai_task SET status = 'cancelled' WHERE id = %s", tid)


async def test_k15_and_roles(env):
    ask_vw = add_task(env.w, "ask", env.users["vw"], {"cipher": "x"}, priority=1)
    ask_ed = add_task(env.w, "search_body", env.users["ed"], {"cipher": "x"}, priority=1)
    # 别人的设备领不到问答任务（owner 和 editor2 都不行）
    assert await claim(env.dev["owner"], ["ask", "search_body"]) is None
    assert await claim(env.dev["ed2"], ["ask", "search_body"]) is None
    # 提问者本人的设备能领；viewer 也能领自己的问答
    t = await claim(env.dev["vw"], ["ask", "search_body"])
    assert t["id"] == ask_vw
    t = await claim(env.dev["ed"], ["ask", "search_body"])
    assert t["id"] == ask_ed
    # viewer 的设备领不到批量任务
    bulk = add_task(env.w, "summarize", env.users["owner"], {"chapter_id": env.ch[0]})
    assert await claim(env.dev["vw"], ["summarize"]) is None
    # 轮换中的世界不领
    sql("UPDATE world SET rotation = %s WHERE id = %s", Jsonb({"to_version": 2}), env.w)
    try:
        assert await claim(env.dev["owner"], ["summarize"]) is None
    finally:
        sql("UPDATE world SET rotation = NULL WHERE id = %s", env.w)
    t = await claim(env.dev["owner"], ["summarize"])
    assert t["id"] == bulk
    # 问答完成后密文从任务里清掉
    r = await env.dev["vw"].post(f"/worker/tasks/{ask_vw}/complete", json={"attempt": 1, "ok": True})
    assert r.status_code == 200
    assert sql1("SELECT payload ? 'cipher' FROM ai_task WHERE id = %s", ask_vw) is False
    # viewer 不能提交批量任务
    r = await env.clients["vw"].post(f"/worlds/{env.w}/ai/tasks", json={"kind": "classify"})
    assert r.status_code == 403
    # priority 顺序：问答（1）先于批量
    add_task(env.w, "classify", env.users["owner"], {}, priority=7)
    q = add_task(env.w, "ask", env.users["owner"], {"cipher": "x"}, priority=1)
    t = await claim(env.dev["owner"])
    assert t["id"] == q
    sql("UPDATE ai_task SET status = 'cancelled' WHERE world_id = %s AND status IN ('queued','running')", env.w)


async def test_chapters_context(env):
    d = env.dev["ed"]
    sql("UPDATE chapter SET body_hash = 'h1', body_rev = 2, key_version = 1 WHERE id = %s", env.ch[0])
    r = await d.get(f"/worker/worlds/{env.w}/chapters", params={"book": env.book})
    assert [x["no"] for x in r.json()] == [1, 2, 3] and r.json()[0]["body_hash"] == "h1"
    r = await d.get(f"/worker/worlds/{env.w}/chapters/{env.ch[0]}")
    assert r.status_code == 200 and r.json()["no"] == 1 and r.json()["body_rev"] == 2
    # scope 不足
    mini = worker_client(make_device(env.users["ed"], "min", ("tasks",))[0])
    assert (await mini.get(f"/worker/worlds/{env.w}/chapters")).status_code == 403
    # 上下文：出场的实体排前面，本章之前的状态
    sql("INSERT INTO appearance (world_id, entity_id, book_id, chapters) VALUES (%s, %s, %s, int4range(1, 5))",
        env.w, env.ent["沈砚"], env.book)
    sql("INSERT INTO entity_state (world_id, entity_id, chapter_id, attrs) VALUES (%s, %s, %s, %s), (%s, %s, %s, %s)",
        env.w, env.ent["沈砚"], env.ch[0], Jsonb({"境界": "炼气五层"}), env.w, env.ent["沈砚"], env.ch[1], Jsonb({"境界": "炼气六层"}))
    r = await d.get(f"/worker/worlds/{env.w}/context", params={"book": env.book, "max_chapter": 3})
    j = r.json()
    assert j["entities"][0]["name"] == "沈砚" and j["entities"][0]["in_book"] is True
    assert j["realm_order"][0] == "炼气" and any(x["name"] == "师徒" for x in j["relation_types"])
    assert [(s["chapter_no"], s["attrs"]["境界"]) for s in j["states"]] == [(2, "炼气六层")]
    j = (await d.get(f"/worker/worlds/{env.w}/context", params={"book": env.book, "max_chapter": 2})).json()
    assert j["states"][0]["attrs"]["境界"] == "炼气五层"


async def test_context_contract_and_entities(env):
    """契约：context 带实体 version、名单内关系（id/src/dst/type/version）、map_layer_id、世界 AI 设置；/entities?ids= 返回详情。"""
    d = env.dev["ed"]
    sql("UPDATE entity SET summary = '主角', attrs = %s WHERE id = %s", Jsonb({"境界": "炼气"}), env.ent["沈砚"])
    rid = sql1("""INSERT INTO relation (id, world_id, book_id, src, dst, type, chapters)
                  VALUES (gen_random_uuid(), %s, %s, %s, %s, '同门', int4range(1, NULL)) RETURNING id""",
               env.w, env.book, env.ent["葛老"], env.ent["沈砚"])
    j = (await d.get(f"/worker/worlds/{env.w}/context", params={"book": env.book, "max_chapter": 3})).json()
    e = next(x for x in j["entities"] if x["name"] == "沈砚")
    assert isinstance(e["version"], int) and e["aliases"] == [] and e["type"] == "人物"
    r = next(x for x in j["relations"] if x["id"] == str(rid))
    assert (r["src"], r["dst"], r["type"], r["chapters"]) == (env.ent["葛老"], env.ent["沈砚"], "同门", [1, None]) and isinstance(r["version"], int)
    assert j["map_layer_id"] is None and set(j["settings"]) == {"sync", "ai"} and j["settings"]["ai"]["extract_threshold"] == 0.6
    lid = sql1("INSERT INTO map_layer (id, world_id, name, image_key, width, height) VALUES (gen_random_uuid(), %s, '人界', 'k', 10, 10) RETURNING id", env.w)
    j = (await d.get(f"/worker/worlds/{env.w}/context", params={"book": env.book})).json()
    assert j["map_layer_id"] == str(lid) and j["states"] == []
    # AI 设置：非敏感配置随 context 与 /me 下发
    r = await env.clients["owner"].put(f"/worlds/{env.w}/settings", json={"ai": {"extract_threshold": 0.7, "max_entities": 20,
                                                                              "tasks": {"summarize": {"on": False}}, "prompts": {"extract": "T {entities}"}}})
    assert r.status_code == 200, r.text
    j = (await d.get(f"/worker/worlds/{env.w}/context")).json()
    assert j["settings"]["ai"]["extract_threshold"] == 0.7 and j["settings"]["ai"]["tasks"]["summarize"]["on"] is False
    me = (await d.get("/worker/me")).json()["worlds"][0]
    assert me["settings"]["ai"]["prompts"]["extract"] == "T {entities}" and set(me["settings"]) == {"sync", "ai"}
    # 实体详情
    ids = f"{env.ent['沈砚']},{env.ent['葛老']}"
    r = await d.get(f"/worker/worlds/{env.w}/entities", params={"ids": ids})
    assert r.status_code == 200, r.text
    by = {x["name"]: x for x in r.json()["items"]}
    assert set(by) == {"沈砚", "葛老"} and by["沈砚"]["summary"] == "主角" and by["沈砚"]["attrs"] == {"境界": "炼气"}
    assert {"aliases", "type", "version", "tags"} <= set(by["沈砚"])
    assert (await d.get(f"/worker/worlds/{env.w}/entities", params={"ids": "x"})).status_code == 422
    assert (await d.get(f"/worker/worlds/{env.w}/entities")).json() == {"items": []}
    other = await env.dev["owner"].get(f"/worker/worlds/{env.w}/entities", params={"ids": str(uuid.uuid4())})
    assert other.json() == {"items": []}
    # 不是成员的世界：看不到任何实体
    r = await d.get(f"/worker/worlds/{uuid.uuid4()}/entities", params={"ids": ids})
    assert r.json() == {"items": []}


async def test_embeddings_retrieve(env):
    d = env.dev["ed"]
    v1 = [1.0] + [0.0] * 1023
    v2 = [0.0, 1.0] + [0.0] * 1022
    r = await d.post(f"/worker/worlds/{env.w}/embeddings", json={"items": [
        {"entity_id": env.ent["沈砚"], "src_hash": "a", "embedding": v1}, {"entity_id": env.ent["葛老"], "src_hash": "b", "embedding": v2}]})
    assert r.status_code == 200, r.text
    await d.post(f"/worker/worlds/{env.w}/embeddings", json={"items": [{"entity_id": env.ent["沈砚"], "src_hash": "a2", "embedding": v1}]})
    assert sql1("SELECT src_hash FROM entity_embedding WHERE entity_id = %s", env.ent["沈砚"]) == "a2"
    r = await d.post(f"/worker/worlds/{env.w}/embeddings", json={"items": [{"entity_id": env.ent["沈砚"], "src_hash": "a", "embedding": [1.0]}]})
    assert r.status_code == 422
    # 全文：search_tsv 里放"落枫"，语义：与沈砚同向
    sql("UPDATE entity SET search_tsv = to_tsvector('simple', '落枫 坊市') WHERE id = %s", env.ent["落枫坊市"])
    # 防剧透：只有沈砚在第 1–4 章出场
    sql("INSERT INTO appearance (world_id, entity_id, book_id, chapters) VALUES (%s, %s, %s, int4range(2, 9)), (%s, %s, %s, int4range(6, 9))",
        env.w, env.ent["落枫坊市"], env.book, env.w, env.ent["葛老"], env.book)
    sql("INSERT INTO relation (id, world_id, book_id, src, dst, type, chapters) VALUES (gen_random_uuid(), %s, %s, %s, %s, '师徒', int4range(1, NULL))",
        env.w, env.book, env.ent["葛老"], env.ent["沈砚"])
    body = {"terms": ["落枫", "沈砚"], "embedding": v1, "book_id": env.book, "max_chapter": 3}
    r = await d.post(f"/worker/worlds/{env.w}/retrieve", json=body)
    assert r.status_code == 200, r.text
    j = r.json()
    names = [e["name"] for e in j["entities"]]
    assert names[0] == "沈砚" and set(names) == {"沈砚", "落枫坊市"}        # 葛老第 6 章才出场，不返回
    assert j["entities"][0]["sources"] == ["fts", "sem"] and "落枫坊市" not in names[:1]
    assert j["neighbors"] == []                                           # 葛老（邻居）还没出场
    j = (await d.post(f"/worker/worlds/{env.w}/retrieve", json={**body, "max_chapter": 8})).json()
    assert {e["name"] for e in j["entities"]} == {"沈砚", "落枫坊市"} | {"葛老"}
    j = (await d.post(f"/worker/worlds/{env.w}/retrieve", json={"terms": ["沈砚"], "book_id": env.book, "max_chapter": 8})).json()
    assert [e["name"] for e in j["entities"]] == ["沈砚"] and j["entities"][0]["sources"] == ["fts"]
    assert any(n["other_name"] == "葛老" and n["type"] == "师徒" for n in j["neighbors"])
    r = await d.post(f"/worker/worlds/{env.w}/retrieve", json={**body, "embedding": [0.1]})
    assert r.status_code == 422


async def test_export_pack(env):
    r = await env.dev["ed"].get(f"/worker/worlds/{env.w}/export-pack")
    if importlib.util.find_spec("app.services.exporter") is None:
        assert r.status_code == 501
    else:
        assert r.status_code in (200, 501)


async def test_revoked_device(env, admin):
    r = await env.clients["ed2"].delete(f"/me/devices/{env.dev_id['ed2']}")
    assert r.status_code == 200
    assert (await env.dev["ed2"].get("/worker/me")).status_code == 401


async def test_claim_skip_worlds(env):
    """AI 设置里关闭了某任务类型的世界：Worker 用 skip 告诉服务端不要领。"""
    tid = add_task(env.w, "classify", env.users["ed"], {"entity_ids": []}, priority=7)
    d = env.dev["ed"]
    r = await d.post("/worker/tasks/claim", json={"kinds": ["classify"], "skip": {"classify": [env.w]}})
    assert r.status_code == 200 and r.json()["task"] is None
    r = await d.post("/worker/tasks/claim", json={"kinds": ["classify"], "skip": {"classify": [str(uuid.uuid4())], "dedup": [env.w]}})
    assert r.json()["task"]["id"] == tid
    sql("UPDATE ai_task SET status = 'cancelled' WHERE id = %s", tid)
