from test_dom_common import mk_book, mk_chapter, setup_world, v


async def test_volumes_arcs_tree(admin):
    s = await setup_world(admin, "ol")
    p, ed, vw, st = s["p"], s["editor"], s["viewer"], s["stranger"]
    b = await mk_book(ed, p, "凡人", core="核心")
    chs = [await mk_chapter(ed, p, b["id"], no=n, title=f"章{n}") for n in range(1, 8)]
    r = await ed.post(f"{p}/outline/volumes", json={"book_id": b["id"], "name": "第一卷", "chapters": [1, 4], "goal": "入门", "hook": "钩子",
                                                      "map_note": "黄枫谷", "realm_note": "炼气", "enemy_note": "墨大夫"})
    assert r.status_code == 200, r.text
    v1 = r.json()
    assert v1["seq"] == 1 and v1["chapters"] == [1, 4]
    v2 = (await ed.post(f"{p}/outline/volumes", json={"book_id": b["id"], "name": "第二卷", "chapters": [4, 7]})).json()
    assert (await ed.post(f"{p}/outline/volumes", json={"book_id": b["id"], "name": "重叠", "chapters": [3, 5]})).status_code == 409
    assert (await ed.post(f"{p}/outline/volumes", json={"book_id": b["id"], "name": "坏", "chapters": [5, 5]})).status_code == 422
    assert (await vw.post(f"{p}/outline/volumes", json={"book_id": b["id"], "name": "x", "chapters": [20, 30]})).status_code == 403
    assert (await st.get(f"{p}/outline")).status_code == 404
    a1 = (await ed.post(f"{p}/outline/arcs", json={"volume_id": v1["id"], "name": "拜师", "chapters": [1, 3], "summary": "s"})).json()
    await ed.post(f"{p}/outline/arcs", json={"volume_id": v1["id"], "name": "试炼", "chapters": [3, 4]})
    # 伏笔：第 2 章埋下、第 5 章回收
    f = (await ed.post(f"{p}/foreshadows", json={"title": "小瓶", "book_id": b["id"], "plant_chapter": 2})).json()
    await ed.post(f"{p}/foreshadows/{f['id']}/steps", json={"chapter_no": 5, "kind": "payoff"})
    tree = (await vw.get(f"{p}/outline", params={"book": b["id"]})).json()
    assert len(tree) == 1 and tree[0]["core"] == "核心"
    vols = tree[0]["volumes"]
    assert [x["name"] for x in vols] == ["第一卷", "第二卷"]
    assert [c["no"] for c in vols[0]["chapters"]] == [1, 2, 3] and [c["no"] for c in vols[1]["chapters"]] == [4, 5, 6]
    assert [a["name"] for a in vols[0]["arcs"]] == ["拜师", "试炼"] and len(vols[0]["arcs"][0]["chapter_ids"]) == 2
    assert [x["title"] for x in vols[0]["foreshadows_planted"]] == ["小瓶"] and vols[0]["foreshadows_paid"] == []
    assert [x["title"] for x in vols[1]["foreshadows_paid"]] == ["小瓶"]
    assert [c["no"] for c in tree[0]["loose_chapters"]] == [7]
    assert len((await vw.get(f"{p}/outline")).json()) == 1
    # 乐观锁
    r = await ed.put(f"{p}/outline/volumes/{v1['id']}", json={"goal": "新目标"}, headers=v(v1))
    assert r.status_code == 200 and r.json()["goal"] == "新目标"
    assert (await ed.put(f"{p}/outline/volumes/{v1['id']}", json={"goal": "旧"}, headers=v(v1))).status_code == 409
    assert (await ed.put(f"{p}/outline/volumes/{v1['id']}", json={"chapters": [1, 5]}, headers=v(r.json()))).status_code == 409   # 与第二卷重叠
    assert (await ed.put(f"{p}/outline/arcs/{a1['id']}", json={"name": "拜师·改"}, headers=v(a1))).json()["name"] == "拜师·改"
    # 删卷：分段一起软删除
    assert (await ed.delete(f"{p}/outline/volumes/{v2['id']}")).status_code == 200
    tree = (await vw.get(f"{p}/outline", params={"book": b["id"]})).json()
    assert [x["name"] for x in tree[0]["volumes"]] == ["第一卷"] and [c["no"] for c in tree[0]["loose_chapters"]] == [4, 5, 6, 7]
    assert (await vw.get(f"{p}/outline/volumes")).json()[0]["name"] == "第一卷"
