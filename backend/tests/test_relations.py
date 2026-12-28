from test_dom_common import mk_book, mk_entity, setup_world, v


async def test_validation_rules(admin):
    s = await setup_world(admin, "rel")
    p, ed, vw, st = s["p"], s["editor"], s["viewer"], s["stranger"]
    b = await mk_book(ed, p)
    a, c, d = await mk_entity(ed, p, "甲"), await mk_entity(ed, p, "乙"), await mk_entity(ed, p, "丙")
    sword = await mk_entity(ed, p, "剑", type_="法宝")
    loc = await mk_entity(ed, p, "黄枫谷", type_="地点")
    post = lambda **k: ed.post(f"{p}/relations", json=k)  # noqa: E731
    # 未定义的类型
    assert (await post(src=a["id"], dst=c["id"], type="不存在")).status_code == 422
    # 起点终点类型：师徒只能 人物 → 人物
    assert (await post(src=a["id"], dst=sword["id"], type="师徒", book_id=b["id"], chapters=[1, None])).status_code == 422
    # 必须带区间（师徒 temporal）
    assert (await post(src=a["id"], dst=c["id"], type="师徒")).status_code == 422
    r = await post(src=a["id"], dst=c["id"], type="师徒", book_id=b["id"], chapters=[1, 50])
    assert r.status_code == 200 and r.json()["chapters"] == [1, 50]
    # 重复（rel_no_dup 排他约束）
    assert (await post(src=a["id"], dst=c["id"], type="师徒", book_id=b["id"], chapters=[10, 20])).status_code == 409
    # 不重叠的区间可以
    assert (await post(src=a["id"], dst=c["id"], type="师徒", book_id=b["id"], chapters=[50, 60])).status_code == 200
    # chapters 必须有 book_id；区间 from<to；自己指向自己
    assert (await post(src=a["id"], dst=c["id"], type="朋友", chapters=[1, 2])).status_code == 422
    assert (await post(src=a["id"], dst=c["id"], type="朋友", book_id=b["id"], chapters=[5, 5])).status_code == 422
    assert (await post(src=a["id"], dst=a["id"], type="朋友", book_id=b["id"], chapters=[1, 2])).status_code == 422
    # 权限与隔离
    assert (await vw.post(f"{p}/relations", json={"src": a["id"], "dst": d["id"], "type": "朋友", "book_id": b["id"], "chapters": [1, 2]})).status_code == 403
    assert (await st.get(f"{p}/relations")).status_code == 404
    assert loc  # 位于：地点 → 地点 才行
    assert (await post(src=sword["id"], dst=loc["id"], type="位于")).status_code == 422


async def test_symmetric_and_exclusive(admin):
    s = await setup_world(admin, "relx")
    p, ed = s["p"], s["editor"]
    b = await mk_book(ed, p)
    a, c, d = await mk_entity(ed, p, "甲"), await mk_entity(ed, p, "乙"), await mk_entity(ed, p, "丙")
    sword, sword2 = await mk_entity(ed, p, "剑一", type_="法宝"), await mk_entity(ed, p, "剑二", type_="法宝")
    post = lambda **k: ed.post(f"{p}/relations", json=k)  # noqa: E731
    # 本命：互斥，同一人同一时间只有一个
    r = await post(src=a["id"], dst=sword["id"], type="本命", book_id=b["id"], chapters=[1, 30])
    assert r.status_code == 200
    r = await post(src=a["id"], dst=sword2["id"], type="本命", book_id=b["id"], chapters=[20, 40])
    assert r.status_code == 409 and r.json()["code"] == "exclusive_conflict"
    r = await post(src=a["id"], dst=sword2["id"], type="本命", book_id=b["id"], chapters=[30, 40])
    assert r.status_code == 200                       # [1,30) 与 [30,40) 不重叠
    # 道侣：双向 + 互斥；乙 → 甲 方向也要算
    r = await post(src=a["id"], dst=c["id"], type="道侣", book_id=b["id"], chapters=[1, 10])
    assert r.status_code == 200
    r = await post(src=d["id"], dst=a["id"], type="道侣", book_id=b["id"], chapters=[5, 8])
    assert r.status_code == 409
    r = await post(src=d["id"], dst=a["id"], type="道侣", book_id=b["id"], chapters=[10, 20])
    assert r.status_code == 200
    # 修改自己时不和自己冲突
    rel = r.json()
    r = await ed.put(f"{p}/relations/{rel['id']}", json={"chapters": [10, 25]}, headers=v(rel))
    assert r.status_code == 200 and r.json()["chapters"] == [10, 25]
    r = await ed.put(f"{p}/relations/{rel['id']}", json={"chapters": [10, 26]}, headers=v(rel))
    assert r.status_code == 409 and r.json()["code"] == "version_conflict"


async def test_slice_delete_restore(admin):
    s = await setup_world(admin, "rels")
    p, ed, vw = s["p"], s["editor"], s["viewer"]
    b = await mk_book(ed, p)
    from test_dom_common import mk_chapter
    await mk_chapter(ed, p, b["id"], no=1, world_year=100)
    await mk_chapter(ed, p, b["id"], no=5, world_year=300)
    a, c = await mk_entity(ed, p, "甲"), await mk_entity(ed, p, "乙")
    r1 = (await ed.post(f"{p}/relations", json={"src": a["id"], "dst": c["id"], "type": "朋友", "book_id": b["id"], "chapters": [1, 3]})).json()
    r2 = (await ed.post(f"{p}/relations", json={"src": a["id"], "dst": c["id"], "type": "仇人", "years": [200, None]})).json()
    q = lambda n: ed.get(f"{p}/relations", params={"book": b["id"], "chapter": n, "entity": a["id"]})  # noqa: E731
    assert [x["type"] for x in (await q(1)).json()] == ["朋友"]           # 第 1 章（100 年）：朋友生效，仇人（200 年起）未生效
    assert [x["type"] for x in (await q(5)).json()] == ["仇人"]           # 第 5 章（300 年）：朋友结束，仇人生效
    # 软删除、恢复
    assert (await vw.delete(f"{p}/relations/{r1['id']}")).status_code == 403
    assert (await ed.delete(f"{p}/relations/{r1['id']}")).status_code == 200
    assert (await ed.get(f"{p}/relations/{r1['id']}")).status_code == 404
    assert (await q(1)).json() == []
    assert (await ed.post(f"{p}/relations/{r1['id']}/restore")).status_code == 200
    assert [x["type"] for x in (await q(1)).json()] == ["朋友"]
    # 端点在回收站时不能恢复关系
    await ed.delete(f"{p}/relations/{r2['id']}")
    await ed.delete(f"{p}/entities/{c['id']}")
    assert (await ed.post(f"{p}/relations/{r2['id']}/restore")).status_code == 409
