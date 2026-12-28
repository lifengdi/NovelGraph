from test_dom_common import mk_book, mk_chapter, mk_entity, setup_world, v


async def test_foreshadow_crud_chain_entities(admin):
    s = await setup_world(admin, "fs")
    p, ed, vw, st, ow = s["p"], s["editor"], s["viewer"], s["stranger"], s["owner"]
    b = await mk_book(ed, p)
    bottle = await mk_entity(ed, p, "小绿瓶", type_="法宝")
    han = await mk_entity(ed, p, "韩立")
    r = await ed.post(f"{p}/foreshadows", json={"title": "神秘小瓶", "category": "物品", "importance": "核心", "description": "来历不明",
                                                "book_id": b["id"], "plant_chapter": 3, "due_chapter": 100, "entity_ids": [bottle["id"], han["id"]]})
    assert r.status_code == 200, r.text
    f = r.json()
    assert f["status"] == "open" and {e["name"] for e in f["entities"]} == {"小绿瓶", "韩立"}
    assert (await vw.post(f"{p}/foreshadows", json={"title": "x"})).status_code == 403
    assert (await st.get(f"{p}/foreshadows")).status_code == 404
    assert (await ed.post(f"{p}/foreshadows", json={"title": "x", "importance": "超级"})).status_code == 422
    # 伏笔链
    for n, k in ((3, "plant"), (40, "reinforce"), (120, "payoff")):
        assert (await ed.post(f"{p}/foreshadows/{f['id']}/steps", json={"chapter_no": n, "kind": k, "note": k})).status_code == 200
    got = (await vw.get(f"{p}/foreshadows/{f['id']}")).json()
    assert [x["kind"] for x in got["steps"]] == ["plant", "reinforce", "payoff"]
    # 删除节点：真删除，只有 owner 的数据库策略允许
    sid = got["steps"][1]["id"]
    assert (await ed.delete(f"{p}/foreshadows/{f['id']}/steps/{sid}")).status_code == 200   # 009：editor 可删
    assert (await ow.delete(f"{p}/foreshadows/{f['id']}/steps/{sid}")).status_code == 404
    assert len((await vw.get(f"{p}/foreshadows/{f['id']}")).json()["steps"]) == 2
    # 相关设定整体替换、再加回来（M8）
    r = await ed.put(f"{p}/foreshadows/{f['id']}/entities", json={"entity_ids": [bottle["id"]]})
    assert [e["name"] for e in r.json()] == ["小绿瓶"]
    r = await ed.put(f"{p}/foreshadows/{f['id']}/entities", json={"entity_ids": [bottle["id"], han["id"]]})
    assert len(r.json()) == 2
    assert [x["id"] for x in (await vw.get(f"{p}/foreshadows", params={"entity": han["id"]})).json()] == [f["id"]]
    # 乐观锁与状态
    r = await ed.put(f"{p}/foreshadows/{f['id']}", json={"status": "paid", "payoff_note": "原来是……"}, headers=v(f))
    assert r.status_code == 200 and r.json()["status"] == "paid" and len(r.json()["entities"]) == 2
    assert (await ed.put(f"{p}/foreshadows/{f['id']}", json={"status": "open"}, headers=v(f))).status_code == 409
    # 软删除、恢复
    assert (await ed.delete(f"{p}/foreshadows/{f['id']}")).status_code == 200
    assert (await vw.get(f"{p}/foreshadows")).json() == []
    assert (await ed.post(f"{p}/foreshadows/{f['id']}/restore")).status_code == 200
    assert len((await vw.get(f"{p}/foreshadows")).json()) == 1


async def test_board(admin):
    s = await setup_world(admin, "fsb")
    p, ed, vw = s["p"], s["editor"], s["viewer"]
    b = await mk_book(ed, p)
    for n in (1, 30):
        await mk_chapter(ed, p, b["id"], no=n)
    mk = lambda **k: ed.post(f"{p}/foreshadows", json={"book_id": b["id"], **k})  # noqa: E731
    await mk(title="未到期", due_chapter=50)
    await mk(title="超期", due_chapter=10)
    await mk(title="无期限")
    await mk(title="已回收", status="paid", due_chapter=5)
    await mk(title="放弃", status="dropped", due_chapter=5)
    j = (await vw.get(f"{p}/foreshadows/board", params={"book": b["id"]})).json()
    assert j["current_chapter"] == 30
    assert [x["title"] for x in j["overdue"]] == ["超期"]
    assert sorted(x["title"] for x in j["pending"]) == ["无期限", "未到期"]
    assert [x["title"] for x in j["paid"]] == ["已回收"] and j["counts"]["dropped"] == 1
    j = (await vw.get(f"{p}/foreshadows/board", params={"chapter": 60})).json()
    assert sorted(x["title"] for x in j["overdue"]) == ["未到期", "超期"]
