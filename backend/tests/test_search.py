"""检索：关键字 / 前缀 / 筛选 / 向量 / RRF 分组 / 章节（仅明文世界）/ 疑似重复。"""
from analysis_helpers import Seed, mkworld, uid
from conftest import make_user

from app import db
from app.services import textindex


def vec(*hot: int) -> str:
    v = [0.0] * 1024
    for h in hot:
        v[h] = 1.0
    return "[" + ",".join(map(str, v)) + "]"


async def test_keyword_prefix_filters(admin):
    w = await mkworld(admin, "搜-关键字")
    s = Seed(await uid(admin), w)
    lamp = await s.entity("法宝", "长明青灯", {"品级": "灵宝"}, ["破灯"], "上古燃灯一脉的本命器", ["金手指"])
    shen = await s.entity("人物", "沈砚", {"灵根": "伪四灵根"}, ["沈青"], "青石镇药农之子，得青灯", ["主角"])
    await s.entity("势力", "青岚宗", {"性质": "正道"}, [], "云梦九国的宗门")

    r = await admin.post(f"/worlds/{w}/search", json={"q": "青灯"})
    assert r.status_code == 200, r.text
    j = r.json()
    assert "青灯" in j["tokens"]
    ids = [x["id"] for x in j["settings"]]
    assert str(shen) in ids                                            # 摘要里有"青灯"
    assert all("keyword" in x["sources"] or "prefix" in x["sources"] for x in j["settings"])
    # 名字前缀（走 entity_name_prefix）
    j = (await admin.post(f"/worlds/{w}/search", json={"q": "长明"})).json()
    assert [x["name"] for x in j["settings"]] == ["长明青灯"] and "prefix" in j["settings"][0]["sources"]
    # 前缀里的通配符被转义
    assert (await admin.post(f"/worlds/{w}/search", json={"q": "%"})).json()["settings"] == []
    # 别名参与分词词典：搜别名
    j = (await admin.post(f"/worlds/{w}/search", json={"q": "破灯"})).json()
    assert str(lamp) in [x["id"] for x in j["settings"]]
    # 条件筛选：类型 / 标签 / 属性
    j = (await admin.post(f"/worlds/{w}/search", json={"q": "青灯", "types": ["法宝"]})).json()
    assert {x["name"] for x in j["settings"]} <= {"长明青灯"}
    j = (await admin.post(f"/worlds/{w}/search", json={"tags": ["主角"]})).json()
    assert [x["name"] for x in j["settings"]] == ["沈砚"]
    j = (await admin.post(f"/worlds/{w}/search", json={"attrs": {"灵根": "伪四灵根"}, "types": ["人物"]})).json()
    assert [x["name"] for x in j["settings"]] == ["沈砚"]
    assert (await admin.post(f"/worlds/{w}/search", json={"q": "青灯", "tags": ["不存在"]})).json()["settings"] == []
    # 密文世界：没有章节检索，也没有语义命中
    assert j["chapters"] == [] and j["semantic"] == []
    # 非成员
    bob = await make_user(admin, "search_outsider")
    assert (await bob.post(f"/worlds/{w}/search", json={"q": "青灯"})).status_code == 404


async def test_dict_cache_follows_entities(admin):
    w = await mkworld(admin, "搜-词典")
    s = Seed(await uid(admin), w)
    async with db.tx("app", s.u) as c:
        before = await textindex.tokenize(c, w, "玄冥真君来了")
    await s.entity("人物", "玄冥真君")
    async with db.tx("app", s.u) as c:
        after = await textindex.tokenize(c, w, "玄冥真君来了")
    assert "玄冥真君" in after and "玄冥真君" not in before


async def test_semantic_rrf_and_chapters(admin):
    w = await mkworld(admin, "搜-语义", encrypt=False)
    s = Seed(await uid(admin), w)
    a = await s.entity("人物", "云鹤真人", summary="青岚宗宗主")
    b = await s.entity("人物", "无关甲")
    c = await s.entity("人物", "无关乙")
    for e, hot in ((a, (1,)), (b, (1, 2)), (c, (500,))):
        await s.run("INSERT INTO entity_embedding (entity_id, world_id, model, src_hash, embedding) VALUES (:e, :w, 'bge-m3', 'h', CAST(:v AS vector))",
                    e=e, w=w, v=vec(*hot))
    r = await admin.post(f"/worlds/{w}/search", json={"q": "云鹤真人", "embedding": [1.0 if i == 1 else 0.0 for i in range(1024)]})
    assert r.status_code == 200, r.text
    j = r.json()
    top = j["settings"][0]
    assert top["name"] == "云鹤真人" and set(top["sources"]) >= {"keyword", "semantic"}       # RRF：两路都命中的排第一
    assert [x["name"] for x in j["semantic"]][0] == "无关甲"                                   # 只有向量命中的单独成组
    assert [x["name"] for x in j["semantic"]] == ["无关甲", "无关乙"]
    # 只给向量
    j = (await admin.post(f"/worlds/{w}/search", json={"embedding": [1.0 if i == 500 else 0.0 for i in range(1024)], "limit": 1})).json()
    assert [x["name"] for x in j["semantic"]] == ["无关乙"]
    # 维度不对
    assert (await admin.post(f"/worlds/{w}/search", json={"embedding": [0.1, 0.2]})).status_code == 422

    # 明文世界才有章节检索
    book = await s.book("卷一")
    await s.chapter(book, 1, 100, "雾里青石镇", "沈砚背着药篓上山采石斛")
    await s.chapter(book, 2, 100, "断崖", "攀崖采药")
    j = (await admin.post(f"/worlds/{w}/search", json={"q": "青石镇"})).json()
    assert [(x["no"], x["title"]) for x in j["chapters"]] == [(1, "雾里青石镇")]


async def test_duplicates(admin):
    w = await mkworld(admin, "搜-重复")
    s = Seed(await uid(admin), w)
    await s.entity("势力", "天剑阁外门弟子甲")
    await s.entity("势力", "天剑阁外门弟子乙")           # 同类型，名字相似
    await s.entity("人物", "沈砚", aliases=["沈青"])
    await s.entity("人物", "沈青灯", aliases=["沈青"])   # 别名相同
    await s.entity("地点", "青石镇")
    await s.entity("势力", "青石镇")                      # 跨类型：只报完全同名
    await s.entity("人物", "完全不相干")
    j = (await admin.get(f"/worlds/{w}/duplicates", params={"threshold": 85})).json()
    pairs = {frozenset((p["a"]["name"], p["b"]["name"])): p for p in j["pairs"]}
    assert frozenset(("天剑阁外门弟子甲", "天剑阁外门弟子乙")) in pairs
    alias = pairs[frozenset(("沈砚", "沈青灯"))]
    assert alias["score"] == 100 and alias["reason"] == "别名相同"
    cross = pairs[frozenset(("青石镇", "青石镇"))]
    assert cross["cross_type"] is True
    assert not any("完全不相干" in (p["a"]["name"], p["b"]["name"]) for p in j["pairs"])
    j = (await admin.get(f"/worlds/{w}/duplicates", params={"threshold": 85, "type": "势力"})).json()
    assert all(p["a"]["type"] == "势力" and p["b"]["type"] == "势力" for p in j["pairs"])
