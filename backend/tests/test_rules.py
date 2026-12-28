"""规则引擎：9 个模板各命中一次、去重、只读身份与超时、局部检查、权限。"""
import uuid

from analysis_helpers import Seed, mkworld, su, uid
from conftest import make_user

from app import db
from app.services import rules_engine as eng


async def _rule(admin, w, template):
    rules = (await admin.get(f"/worlds/{w}/rules")).json()
    return next(r for r in rules if r["template"] == template)


async def test_all_nine_templates_hit(admin):
    w = await mkworld(admin, "规则-全部")
    s = Seed(await uid(admin), w)
    book = await s.book("卷一")
    ch = {n: await s.chapter(book, n, y) for n, y in ((1, 100), (2, 101), (3, 105), (5, 106))}

    # dead_reappears：死后又出现在事件里（回忆角色豁免）
    dead = await s.entity("人物", "亡者", {"灵根": "天灵根"})
    await s.state(dead, ch[2], {"存活": False})
    await s.event(ch[3], "亡者归来", {dead: "参与"})
    await s.event(ch[3], "忆往昔", {dead: "回忆"})
    # realm_regress：元婴 -> 筑基，没有跌境事件
    fall = await s.entity("人物", "跌落者", {"灵根": "天灵根"})
    await s.state(fall, ch[1], {"境界": "元婴初期"})
    await s.state(fall, ch[3], {"境界": "筑基中期"})
    # 有跌境事件的不报
    ok_fall = await s.entity("人物", "受伤者", {"灵根": "天灵根"})
    await s.state(ok_fall, ch[1], {"境界": "结丹后期"})
    await s.event(ch[2], "被废修为，跌境", {ok_fall: "主角"})
    await s.state(ok_fall, ch[3], {"境界": "筑基初期"})
    # item_after_destroyed
    sword = await s.entity("法宝", "青竹剑")
    owner = await s.entity("人物", "持剑人", {"灵根": "天灵根"})
    await s.state(sword, ch[2], {"状态": "损毁"})
    await s.relation(owner, sword, "持有", book, "[3,6)")
    # age_mismatch：世界历过了 5 年，年龄涨了 20
    old = await s.entity("人物", "老得快", {"灵根": "天灵根"})
    await s.state(old, ch[1], {"年龄": 20})
    await s.state(old, ch[3], {"年龄": 40})
    # cross_realm_kill：炼气杀元婴
    killer = await s.entity("人物", "杀手", {"灵根": "天灵根"})
    victim = await s.entity("人物", "大能", {"灵根": "天灵根"})
    await s.state(killer, ch[1], {"境界": "炼气三层"})
    await s.state(victim, ch[1], {"境界": "元婴初期"})
    await s.event(ch[2], "越阶斩杀", {killer: "击杀者", victim: "被击杀"})
    # foreshadow_overdue：计划第 2 章回收，书已写到第 5 章（宽限 10 章不够 -> 改参数）
    fs = await s.foreshadow("玉片来历", 2, book)
    # exclusive_overlap：两个道侣时间重叠
    me, p1, p2 = [await s.entity("人物", n, {"灵根": "天灵根"}) for n in ("多情人", "甲女", "乙女")]
    await s.relation(me, p1, "道侣", book, "[1,5)")
    await s.relation(me, p2, "道侣", book, "[3,6)")
    # similar_names
    await s.entity("势力", "天剑阁外门弟子甲")
    await s.entity("势力", "天剑阁外门弟子乙")
    # required_field：缺灵根的人物
    nofield = await s.entity("人物", "没写灵根")

    # 非 owner 不能改规则：先让 owner 改参数
    fr = await _rule(admin, w, "foreshadow_overdue")
    r = await admin.put(f"/worlds/{w}/rules/{fr['id']}", json={"params": {"grace_chapters": 0}})
    assert r.status_code == 200 and r.json()["params"] == {"grace_chapters": 0}
    sr = await _rule(admin, w, "similar_names")
    await admin.put(f"/worlds/{w}/rules/{sr['id']}", json={"params": {"threshold": 85}})

    r = await admin.post(f"/worlds/{w}/rules/run")
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["errors"] == []
    assert set(j["by_rule"]) == set(eng.CHECKS), j["by_rule"]      # 9 个模板都至少命中一次
    assert j["new"] == sum(j["by_rule"].values())

    vs = (await admin.get(f"/worlds/{w}/violations", params={"status": "open"})).json()
    by = {}
    for v in vs:
        by.setdefault(v["template"], []).append(v)
    assert len(by["dead_reappears"]) == 1 and str(dead) in by["dead_reappears"][0]["subject_ids"]     # 回忆角色豁免
    assert [str(fall)] == [x for v in by["realm_regress"] for x in v["subject_ids"] if x in (str(fall), str(ok_fall))]    # 有跌境事件的不报
    assert str(sword) in by["item_after_destroyed"][0]["subject_ids"]
    assert str(old) in by["age_mismatch"][0]["subject_ids"]
    assert {str(killer), str(victim)} <= set(by["cross_realm_kill"][0]["subject_ids"])
    assert by["foreshadow_overdue"][0]["subject_ids"] == [str(fs)]
    assert str(me) in by["exclusive_overlap"][0]["subject_ids"] and len(by["exclusive_overlap"][0]["subject_ids"]) == 3
    assert "天剑阁外门弟子" in by["similar_names"][0]["message"]
    assert [v["subject_ids"] for v in by["required_field"]] == [[str(nofield)]]
    assert all(v["severity"] in ("error", "warn", "info") and v["message"] for v in vs)
    # subjects 解析出名称和类型，伏笔违规指向 foreshadow；severity 过滤
    assert by["required_field"][0]["subjects"] == [{"id": str(nofield), "kind": "entity", "name": "没写灵根", "type": "人物"}]
    assert by["foreshadow_overdue"][0]["subjects"][0]["kind"] == "foreshadow"
    sev = by["required_field"][0]["severity"]
    only = (await admin.get(f"/worlds/{w}/violations", params={"status": "open", "severity": sev})).json()
    assert only and all(v["severity"] == sev for v in only)

    # 去重：再跑一次不新增
    assert (await admin.post(f"/worlds/{w}/rules/run")).json()["new"] == 0
    # 忽略 / 重开
    vid = by["required_field"][0]["id"]
    assert (await admin.post(f"/worlds/{w}/violations/{vid}/ignore")).json()["status"] == "ignored"
    assert (await admin.post(f"/worlds/{w}/rules/run")).json()["new"] == 0                 # 忽略过的不会再冒出来
    ig = (await admin.get(f"/worlds/{w}/violations", params={"status": "ignored"})).json()
    assert [v["id"] for v in ig] == [vid]
    assert (await admin.post(f"/worlds/{w}/violations/{vid}/reopen")).json()["status"] == "open"
    # 修好之后全量检查把它标为 fixed
    await s.run("UPDATE entity SET attrs = attrs || '{\"灵根\": \"伪灵根\"}' WHERE id = :e", e=nofield)
    j = (await admin.post(f"/worlds/{w}/rules/run")).json()
    assert j["fixed"] == 1
    assert [v["id"] for v in (await admin.get(f"/worlds/{w}/violations", params={"status": "fixed"})).json()] == [vid]


async def test_rule_crud_permissions(admin):
    w = await mkworld(admin, "规则-权限")
    ed, vw = await make_user(admin, "rule_editor"), await make_user(admin, "rule_viewer")
    for client, role in ((ed, "editor"), (vw, "viewer")):
        su("INSERT INTO world_member (world_id, user_id, role) VALUES (%s, %s, %s)", w, uuid.UUID((await client.get("/auth/session")).json()["user"]["id"]), role)
    body = {"template": "required_field", "params": {"type": "势力", "field": "性质"}, "severity": "info"}
    assert (await ed.post(f"/worlds/{w}/rules", json=body)).status_code == 403          # 只有 owner 改规则
    r = await admin.post(f"/worlds/{w}/rules", json=body)
    assert r.status_code == 200
    rid = r.json()["id"]
    assert (await admin.post(f"/worlds/{w}/rules", json={**body, "template": "nope"})).status_code == 422
    assert (await ed.put(f"/worlds/{w}/rules/{rid}", json={"enabled": False})).status_code == 403
    assert (await ed.delete(f"/worlds/{w}/rules/{rid}")).status_code == 403
    assert (await vw.get(f"/worlds/{w}/rules")).status_code == 200                         # viewer 可读
    assert (await vw.post(f"/worlds/{w}/rules/run")).status_code == 403                    # 检查要 editor
    assert (await ed.post(f"/worlds/{w}/rules/run")).status_code == 200
    templates = (await vw.get(f"/worlds/{w}/rules/templates")).json()
    assert {t["template"] for t in templates} == set(eng.CHECKS)
    # 停用后不再检查；带违规的规则删除时违规记录一起删
    s = Seed(await uid(admin), w)
    await s.entity("势力", "无性质宗")
    assert (await admin.post(f"/worlds/{w}/rules/run")).json()["by_rule"].get("required_field", 0) >= 1
    assert (await admin.put(f"/worlds/{w}/rules/{rid}", json={"enabled": False})).json()["enabled"] is False
    assert (await admin.delete(f"/worlds/{w}/rules/{rid}")).status_code == 200
    assert all(v["rule_id"] != rid for v in (await admin.get(f"/worlds/{w}/violations")).json())
    assert (await admin.delete(f"/worlds/{w}/rules/{rid}")).status_code == 404


async def test_check_related_only_runs_relevant_rules(admin):
    w = await mkworld(admin, "规则-局部")
    s = Seed(await uid(admin), w)
    book = await s.book("B")
    await s.foreshadow("早该回收", 1, book)
    await s.chapter(book, 20, 100)
    a = await s.entity("人物", "有灵根", {"灵根": "天灵根"})
    b = await s.entity("人物", "无灵根")
    other = await s.entity("人物", "另一个无灵根")
    # 保存 b 之后：只检查和 b 有关的规则、只看 b
    r = await admin.post(f"/worlds/{w}/rules/check", json={"kind": "entity", "ids": [str(b)]})
    j = r.json()
    assert j["new"] == 1 and list(j["by_rule"]) == ["required_field"] and j["errors"] == []
    assert "foreshadow_overdue" not in j["ran"] and "required_field" in j["ran"]
    vs = (await admin.get(f"/worlds/{w}/violations")).json()
    assert [v["subject_ids"] for v in vs] == [[str(b)]]                                  # other 没被检查，伏笔规则没跑
    # 供别的模块调用：传业务连接
    async with db.tx("app", s.u) as c:
        assert await eng.check_related(c, w, "entity", [a, other]) == 1
        assert await eng.check_related(c, w, "entity", [other]) == 0                     # 已有 open，不重复
        assert await eng.check_related(c, w, "foreshadow", []) == 0
    async with db.tx("app", s.u) as c:
        assert await eng.check_related(c, w, "chapter", [uuid.uuid4()]) >= 1             # 章节相关：伏笔超期
    assert (await admin.post(f"/worlds/{w}/rules/check", json={"kind": "entity", "ids": []})).status_code == 422


async def test_readonly_role_and_timeout(admin, monkeypatch):
    w = await mkworld(admin, "规则-只读")
    s = Seed(await uid(admin), w)
    seen = {}

    async def spy(c, world, p, scope, order):
        seen["user"] = await db.scalar(c, "SELECT current_user")
        seen["timeout"] = await db.scalar(c, "SHOW statement_timeout")
        try:                                   # 只读身份：写表被数据库拒绝
            async with c.begin_nested():
                await db.execute(c, "UPDATE rule SET note = 'x' WHERE world_id = :w", w=world)
        except Exception as e:  # noqa: BLE001
            seen["write"] = type(e).__name__
        return [eng.Found([uuid.uuid4()], "spy")]

    async def slow(c, world, p, scope, order):
        await db.scalar(c, "SELECT pg_sleep(6)")
        return []

    monkeypatch.setitem(eng.CHECKS, "dead_reappears", spy)
    monkeypatch.setitem(eng.CHECKS, "similar_names", slow)
    async with db.tx("app", s.u) as c:
        res = await eng.run_all(c, w)
        assert await db.scalar(c, "SELECT current_user") == "novel_app"           # 写违规前已 RESET ROLE
        assert await db.scalar(c, "SHOW statement_timeout") != "5s"
        assert await db.scalar(c, "SELECT count(*) FROM rule_violation WHERE world_id = :w AND message = 'spy'", w=w) == 1
    assert seen["user"] == "novel_ro" and seen["timeout"] == "5s" and seen["write"] == "ProgrammingError"
    assert [e["template"] for e in res.errors] == ["similar_names"] and "QueryCanceled" in res.errors[0]["error"]
    assert res.by_rule["dead_reappears"] == 1          # 一条超时不拖垮其他规则
