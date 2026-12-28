"""图谱：邻居（时间切片、截断）、路径、概览聚合、中心度、快照、对比、时间线。"""
from analysis_helpers import Seed, mkworld, uid
from conftest import make_user

from app.routers import graph as graph_mod


async def _world(admin, name):
    w = await mkworld(admin, name)
    s = Seed(await uid(admin), w)
    return w, s


async def test_neighbors_time_slice_and_color(admin):
    w, s = await _world(admin, "图-切片")
    a, b, c, d = [await s.entity("人物", n) for n in "甲乙丙丁"]
    sect = await s.entity("势力", "青岚宗")
    book = await s.book("第一部")
    for no, y in ((1, 100), (2, 100), (3, 110), (4, 110)):
        await s.chapter(book, no, y)
    await s.relation(a, b, "朋友", book, "[1,3)")        # 第 1-2 章
    await s.relation(b, c, "朋友", book, "[3,5)")        # 第 3-4 章
    await s.relation(a, d, "师徒", book, None)           # 全书有效
    await s.relation(a, sect, "所属", None, None, "[100,105)")   # 全局关系，世界历 100-104

    r = await admin.post(f"/worlds/{w}/graph/neighbors", json={"start": str(a), "depth": 2, "book": str(book), "chapter_no": 1})
    assert r.status_code == 200, r.text
    j = r.json()
    names = {n["name"] for n in j["nodes"]}
    assert names == {"甲", "乙", "丁", "青岚宗"}          # 第 1 章：乙-丙 还没发生
    assert j["truncated"] is False
    colors = {n["name"]: n["color"] for n in j["nodes"]}
    assert colors["甲"] == "#4f7cff" and colors["青岚宗"] == "#d24f4f"       # schema_def.body.display.color
    assert {e["type"] for e in j["edges"]} == {"朋友", "师徒", "所属"}

    # 第 3 章（世界历 110）：甲乙关系结束、全局关系过期；乙丙开始，但从甲出发已经走不到乙
    r = await admin.post(f"/worlds/{w}/graph/neighbors", json={"start": str(a), "depth": 3, "book": str(book), "chapter_no": 3})
    assert {n["name"] for n in r.json()["nodes"]} == {"甲", "丁"}
    # 直接给 world_year 也行
    r = await admin.post(f"/worlds/{w}/graph/neighbors", json={"start": str(a), "depth": 1, "book": str(book), "chapter_no": 1, "world_year": 120})
    assert "青岚宗" not in {n["name"] for n in r.json()["nodes"]}
    # 方向：从乙出发只看入边
    r = await admin.post(f"/worlds/{w}/graph/neighbors", json={"start": str(b), "depth": 1, "direction": "in", "book": str(book), "chapter_no": 1})
    assert {n["name"] for n in r.json()["nodes"]} == {"甲", "乙"}
    # 类型过滤
    r = await admin.post(f"/worlds/{w}/graph/neighbors", json={"start": str(a), "depth": 1, "types": ["师徒"], "book": str(book), "chapter_no": 1})
    assert {n["name"] for n in r.json()["nodes"]} == {"甲", "丁"}
    # 深度只能 1-3
    r = await admin.post(f"/worlds/{w}/graph/neighbors", json={"start": str(a), "depth": 4})
    assert r.status_code == 422


async def test_neighbors_truncated_and_isolation(admin):
    w, s = await _world(admin, "图-截断")
    hub = await s.entity("人物", "中心")
    book = await s.book("B")
    for i in range(30):
        x = await s.entity("人物", f"路人{i}")
        await s.relation(hub, x, "朋友", book, None)
    r = await admin.post(f"/worlds/{w}/graph/neighbors", json={"start": str(hub), "depth": 1, "book": str(book), "chapter_no": 1, "max_nodes": 5})
    j = r.json()
    assert j["truncated"] is True and len(j["nodes"]) <= 5
    r = await admin.post(f"/worlds/{w}/graph/neighbors", json={"start": str(hub), "depth": 1, "book": str(book), "chapter_no": 1, "max_nodes": 100})
    assert r.json()["truncated"] is False and len(r.json()["nodes"]) == 31
    bob = await make_user(admin, "graph_outsider")
    r = await bob.post(f"/worlds/{w}/graph/neighbors", json={"start": str(hub), "depth": 1})
    assert r.status_code == 404


async def test_path_overview_centrality(admin, monkeypatch):
    w, s = await _world(admin, "图-路径")
    ids = [await s.entity("人物", f"点{i}") for i in range(6)]
    lonely = await s.entity("人物", "孤岛")
    book = await s.book("B")
    for x, y in zip(ids, ids[1:]):
        await s.relation(x, y, "朋友", book, None)
    await s.relation(ids[0], ids[5], "仇人", book, "[10,20)")          # 第 1 章看不到这条捷径
    r = await admin.post(f"/worlds/{w}/graph/path", json={"src": str(ids[0]), "dst": str(ids[3]), "book": str(book), "chapter_no": 1})
    j = r.json()
    assert j["found"] and j["length"] == 3 and [n["name"] for n in j["nodes"]] == ["点0", "点1", "点2", "点3"] and len(j["edges"]) == 3
    r = await admin.post(f"/worlds/{w}/graph/path", json={"src": str(ids[0]), "dst": str(ids[5]), "book": str(book), "chapter_no": 1})
    assert r.json()["found"] is False          # 路径只在起点 3 跳子图里找：5 跳够不到
    r = await admin.post(f"/worlds/{w}/graph/path", json={"src": str(ids[0]), "dst": str(ids[5]), "book": str(book), "chapter_no": 12})
    assert r.json()["length"] == 1
    r = await admin.post(f"/worlds/{w}/graph/path", json={"src": str(ids[0]), "dst": str(lonely)})
    assert r.json()["found"] is False

    # 概览：小图原样返回，缓存；超过阈值按社区聚合
    r = await admin.get(f"/worlds/{w}/graph/overview")
    j = r.json()
    assert j["clustered"] is False and len(j["nodes"]) == 7 and len(j["edges"]) == 6
    assert any(k[0] == "overview" and k[1] == w for k in graph_mod._cache)
    graph_mod.clear_cache()
    monkeypatch.setattr(graph_mod, "CLUSTER_THRESHOLD", 3)
    j = (await admin.get(f"/worlds/{w}/graph/overview")).json()
    assert j["clustered"] is True and all(n["type"] == "cluster" for n in j["nodes"])
    assert sum(n["size"] for n in j["nodes"]) == 7
    # 带书章的概览按时间切片
    graph_mod.clear_cache()
    monkeypatch.setattr(graph_mod, "CLUSTER_THRESHOLD", 1500)
    j = (await admin.get(f"/worlds/{w}/graph/overview", params={"book": str(book), "chapter": 1})).json()
    assert len(j["edges"]) == 5

    c = (await admin.get(f"/worlds/{w}/graph/centrality")).json()
    assert c["total"] == 7 and c["nodes"][0]["name"] in ("点1", "点2", "点3", "点4", "点0", "点5")
    top = {n["name"]: n for n in c["nodes"]}
    assert top["孤岛"]["degree"] == 0 and top["点1"]["betweenness"] > 0 and top["点1"]["degree_centrality"] > 0


async def test_snapshot_compare_timeline(admin):
    w, s = await _world(admin, "图-快照")
    shen, lin, boss = await s.entity("人物", "沈砚"), await s.entity("人物", "林栖梧"), await s.entity("人物", "反派")
    b1, b2 = await s.book("卷一", 1), await s.book("卷二", 2)
    c1, c2, c3 = [await s.chapter(b1, n, 100 + n) for n in (1, 2, 3)]
    d1 = await s.chapter(b2, 1, 200)
    await s.relation(shen, lin, "道侣", b1, "[2,4)")
    await s.state(shen, c1, {"境界": "炼气三层", "存活": True})
    await s.state(shen, c3, {"境界": "筑基初期"})
    await s.state(boss, c2, {"存活": False})
    await s.state(boss, d1, {"境界": "鬼修"})        # 之后没再写存活：死亡仍然有效
    await s.event(c2, "青岚宗入门", {shen: "主角"})
    await s.event(c3, "血战", {shen: "主角", boss: "死者"}, seq=2)

    r = await admin.get(f"/worlds/{w}/snapshot", params={"book": str(b1), "chapter": 1})
    assert r.status_code == 200, r.text
    j = r.json()
    st = {e["name"]: e for e in j["entities"]}
    assert j["world_year"] == 101 and j["relations"] == []
    assert st["沈砚"]["state"]["境界"] == "炼气三层" and st["沈砚"]["alive"] is True
    assert st["林栖梧"]["has_state"] is False and st["反派"]["alive"] is True       # 第 1 章时还没死
    j = (await admin.get(f"/worlds/{w}/snapshot", params={"book": str(b1), "chapter": 3})).json()
    st = {e["name"]: e for e in j["entities"]}
    assert st["沈砚"]["state"]["境界"] == "筑基初期" and st["反派"]["alive"] is False
    assert [(x["src_name"], x["type"], x["dst_name"]) for x in j["relations"]] == [("沈砚", "道侣", "林栖梧")]
    j = (await admin.get(f"/worlds/{w}/snapshot", params={"book": str(b2), "chapter": 1})).json()
    st = {e["name"]: e for e in j["entities"]}
    assert st["反派"]["alive"] is False and st["反派"]["state"] == {"境界": "鬼修"}       # 最后一条状态；存活标记沿用更早的记录
    assert (await admin.get(f"/worlds/{w}/snapshot", params={"book": str(b1), "chapter": 99})).status_code == 404

    r = await admin.get(f"/worlds/{w}/compare", params={"entity": str(shen), "a": f"{b1}:1", "b": f"{b1}:3"})
    j = r.json()
    assert j["a"]["state"]["境界"] == "炼气三层" and j["b"]["state"]["境界"] == "筑基初期"
    assert j["diff"]["境界"] == ["炼气三层", "筑基初期"] and j["relations_added"] == 1
    assert (await admin.get(f"/worlds/{w}/compare", params={"entity": str(shen), "a": "bad", "b": f"{b1}:3"})).status_code == 422

    j = (await admin.get(f"/worlds/{w}/timeline", params={"book": str(b1)})).json()
    assert {g["content"] for g in j["groups"]} == {"沈砚", "反派"}
    kinds = [(i["kind"], i["content"]) for i in j["items"]]
    assert ("event", "血战") in kinds and ("death", "死亡") in kinds and ("realm", "— → 炼气三层") in kinds and ("realm", "炼气三层 → 筑基初期") in kinds
    assert [i["start"] for i in j["items"]] == sorted(i["start"] for i in j["items"])
    assert [a["no"] for a in j["axis"]] == [1, 2, 3]
