from test_dom_common import mk_book, mk_chapter, mk_entity, setup_world, v


async def test_crud_permissions_isolation(admin):
    s = await setup_world(admin, "ent")
    p, ed, vw, st = s["p"], s["editor"], s["viewer"], s["stranger"]
    e = await mk_entity(ed, p, "韩立", aliases=["韩跑跑", "二愣子"], summary="凡人修仙", attrs={"灵根": "伪灵根"}, tags=["主角"])
    assert e["version"] == 1 and e["aliases"] == ["韩跑跑", "二愣子"]
    # viewer 能读、不能写
    assert (await vw.get(f"{p}/entities/{e['id']}/raw")).status_code == 200
    r = await vw.post(f"{p}/entities", json={"type": "人物", "name": "x"})
    assert r.status_code == 403
    r = await vw.put(f"{p}/entities/{e['id']}", json={"name": "x"}, headers=v(e))
    assert r.status_code == 403
    # 别的世界看不到
    assert (await st.get(f"{p}/entities")).status_code == 404
    assert (await st.get(f"{p}/entities/{e['id']}")).status_code == 404
    # 乐观锁
    r = await ed.put(f"{p}/entities/{e['id']}", json={"summary": "新"})
    assert r.status_code == 428
    r = await ed.put(f"{p}/entities/{e['id']}", json={"summary": "新"}, headers=v(e))
    assert r.status_code == 200 and r.json()["version"] == 2
    r = await ed.put(f"{p}/entities/{e['id']}", json={"summary": "旧"}, headers=v(e))
    assert r.status_code == 409 and r.json()["details"]["current"]["summary"] == "新"


async def test_schema_validation(admin):
    s = await setup_world(admin, "entv")
    p, ed = s["p"], s["editor"]
    r = await ed.post(f"{p}/entities", json={"type": "人物", "name": "甲", "attrs": {"灵根": "不存在的灵根"}})
    assert r.status_code == 422 and r.json()["details"]["errors"]
    r = await ed.post(f"{p}/entities", json={"type": "不存在的类型", "name": "甲"})
    assert r.status_code == 422
    r = await ed.post(f"{p}/entities", json={"type": "人物", "name": "甲", "attrs": {"灵根": "天灵根", "额外": 1}})
    assert r.status_code == 200


async def test_filters_and_search(admin):
    s = await setup_world(admin, "entf")
    p, ed = s["p"], s["editor"]
    b = await mk_book(ed, p)
    a = await mk_entity(ed, p, "厉飞雨", tags=["武者"], summary="墨大夫的弟子")
    await mk_entity(ed, p, "青竹蜂云剑", type_="法宝", aliases=["竹剑"])
    r = await ed.put(f"{p}/appearances", json={"entity_id": a["id"], "book_id": b["id"], "chapters": [1, 10]})
    assert r.status_code == 200
    assert [x["name"] for x in (await ed.get(f"{p}/entities", params={"type": "法宝"})).json()] == ["青竹蜂云剑"]
    assert [x["name"] for x in (await ed.get(f"{p}/entities", params={"tag": "武者"})).json()] == ["厉飞雨"]
    assert [x["name"] for x in (await ed.get(f"{p}/entities", params={"book": b["id"]})).json()] == ["厉飞雨"]
    assert [x["name"] for x in (await ed.get(f"{p}/entities", params={"q": "竹剑"})).json()] == ["青竹蜂云剑"]
    assert [x["name"] for x in (await ed.get(f"{p}/entities", params={"q": "弟子"})).json()] == ["厉飞雨"]
    counts = (await ed.get(f"{p}/entities/counts")).json()
    assert counts == {"人物": 1, "法宝": 1}
    # 分页
    rs = (await ed.get(f"{p}/entities", params={"limit": 1})).json()
    nxt = (await ed.get(f"{p}/entities", params={"limit": 1, "after": rs[0]["id"]})).json()
    assert len(rs) == 1 and len(nxt) == 1 and rs[0]["id"] != nxt[0]["id"]


async def test_tsv_and_dict_rev(admin):
    s = await setup_world(admin, "entt")
    p, ed, ow = s["p"], s["editor"], s["owner"]
    rev0 = (await ow.get(f"/worlds/{s['w']}")).json()["dict_rev"]
    e = await mk_entity(ow, p, "南宫婉", aliases=["婉儿"], summary="掩月宗长老", attrs={"出身": "掩月宗"})
    rev1 = (await ow.get(f"/worlds/{s['w']}")).json()["dict_rev"]
    assert rev1 == rev0 + 1                      # owner 的名字变化会 +1
    # 摘要变化不动词典
    r = await ow.put(f"{p}/entities/{e['id']}", json={"summary": "新摘要"}, headers=v(e))
    assert (await ow.get(f"/worlds/{s['w']}")).json()["dict_rev"] == rev1
    e = r.json()
    r = await ow.put(f"{p}/entities/{e['id']}", json={"aliases": ["婉儿", "南宫仙子"]}, headers=v(e))
    assert (await ow.get(f"/worlds/{s['w']}")).json()["dict_rev"] == rev1 + 1
    # 搜索：按别名能找到（editor 写入同样能被搜到）
    e2 = await mk_entity(ed, p, "墨彩环")
    r = await ed.get(f"{p}/entities", params={"q": "墨彩环"})
    assert [x["id"] for x in r.json()] == [e2["id"]]


async def test_detail_time_slice_soft_delete(admin):
    s = await setup_world(admin, "entd")
    p, ed, ow = s["p"], s["editor"], s["owner"]
    b1 = await mk_book(ed, p, "一部")
    chs = [await mk_chapter(ed, p, b1["id"], no=n, title=f"第{n}章") for n in (1, 2, 3)]
    han = await mk_entity(ed, p, "韩立")
    mo = await mk_entity(ed, p, "墨大夫")
    sword = await mk_entity(ed, p, "小绿瓶", type_="法宝")
    # 状态演化
    for ch, st in ((chs[0], {"境界": "炼气", "存活": True}), (chs[2], {"境界": "筑基"})):
        r = await ed.put(f"{p}/states", json={"entity_id": han["id"], "chapter_id": ch["id"], "attrs": st})
        assert r.status_code == 200, r.text
    # 事件
    r = await ed.post(f"{p}/events", json={"chapter_id": chs[1]["id"], "title": "拜师", "roles": [{"entity_id": han["id"], "role": "主角"}]})
    assert r.status_code == 200, r.text
    # 关系：书内、有区间
    r = await ed.post(f"{p}/relations", json={"src": mo["id"], "dst": han["id"], "type": "师徒", "book_id": b1["id"], "chapters": [1, 3]})
    assert r.status_code == 200, r.text
    r = await ed.post(f"{p}/relations", json={"src": han["id"], "dst": sword["id"], "type": "持有", "book_id": b1["id"], "chapters": [2, None]})
    assert r.status_code == 200, r.text
    d = (await ed.get(f"{p}/entities/{han['id']}")).json()
    assert d["state"] == {"境界": "筑基", "存活": True} and len(d["states"]) == 2
    assert len(d["events"]) == 1 and d["events"][0]["role"] == "主角" and len(d["relations"]) == 2
    assert d["fields"]
    # 切片：第 1 章 —— 只有炼气，没有持有关系（从第 2 章起）
    d1 = (await ed.get(f"{p}/entities/{han['id']}", params={"book": b1["id"], "chapter": 1})).json()
    assert d1["state"]["境界"] == "炼气" and d1["events"] == []
    assert [r["type"] for r in d1["relations"]] == ["师徒"]
    d2 = (await ed.get(f"{p}/entities/{han['id']}", params={"book": b1["id"], "chapter": 2})).json()
    assert d2["state"]["境界"] == "炼气" and len(d2["events"]) == 1 and sorted(r["type"] for r in d2["relations"]) == ["师徒", "持有"]
    d3 = (await ed.get(f"{p}/entities/{han['id']}", params={"book": b1["id"], "chapter": 3})).json()
    assert d3["state"]["境界"] == "筑基" and [r["type"] for r in d3["relations"]] == ["持有"]   # 师徒区间 [1,3) 已结束
    # 软删除与恢复
    r = await ed.delete(f"{p}/entities/{sword['id']}")
    assert r.status_code == 200
    assert (await ed.get(f"{p}/entities/{sword['id']}")).status_code == 404
    assert sword["id"] not in [x["id"] for x in (await ed.get(f"{p}/entities")).json()]
    r = await s["viewer"].post(f"{p}/entities/{sword['id']}/restore")
    assert r.status_code == 403
    r = await ed.post(f"{p}/entities/{sword['id']}/restore")
    assert r.status_code == 200 and r.json()["deleted_at"] is None
    assert (await ed.get(f"{p}/entities/{sword['id']}")).status_code == 200
