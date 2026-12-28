from test_dom_common import mk_entity, setup_world, v


async def test_history_diff_revert(admin):
    s = await setup_world(admin, "hi")
    p, ed, vw, st = s["p"], s["editor"], s["viewer"], s["stranger"]
    e = await mk_entity(ed, p, "韩立", summary="初稿", tags=["a"], attrs={"灵根": "伪灵根"})
    r = await ed.put(f"{p}/entities/{e['id']}", json={"summary": "二稿", "tags": ["a", "b"], "name": "韩立·改"}, headers=v(e))
    e2 = r.json()
    rs = (await vw.get(f"{p}/history", params={"tbl": "entity", "row_id": e["id"]})).json()
    assert [x["op"] for x in rs] == ["U", "I"] and rs[0]["actor_name"].startswith("hi_ed")
    assert sorted(rs[0]["changed_fields"]) == ["name", "summary", "tags"]
    assert (await st.get(f"{p}/history")).status_code == 404
    d = (await vw.get(f"{p}/history/{rs[0]['id']}")).json()
    by = {x["field"]: x for x in d["diff"]}
    assert by["summary"]["before"] == "初稿" and by["summary"]["after"] == "二稿" and by["summary"]["changed"] is True
    assert by["type"]["changed"] is False and "search_tsv" not in by
    # 回滚部分字段：需要版本；viewer 不行
    hid = rs[0]["id"]
    assert (await vw.post(f"{p}/history/{hid}/revert", json={"fields": ["summary"], "version": e2["version"]})).status_code == 403
    assert (await ed.post(f"{p}/history/{hid}/revert", json={"fields": ["summary"]})).status_code == 428
    assert (await ed.post(f"{p}/history/{hid}/revert", json={"fields": ["id"], "version": e2["version"]})).status_code == 422
    r = await ed.post(f"{p}/history/{hid}/revert", json={"fields": ["summary", "tags"], "version": e2["version"]})
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["summary"] == "初稿" and j["tags"] == ["a"] and j["name"] == "韩立·改" and j["version"] == e2["version"] + 1
    # 版本过期 → 409
    r = await ed.post(f"{p}/history/{hid}/revert", json={"fields": ["name"], "version": e2["version"]})
    assert r.status_code == 409
    # 回滚操作本身也进了历史
    top = (await vw.get(f"{p}/history", params={"tbl": "entity", "row_id": e["id"], "limit": 1})).json()[0]
    assert top["op"] == "U" and "summary" in top["changed_fields"]
    # 分页
    older = (await vw.get(f"{p}/history", params={"tbl": "entity", "row_id": e["id"], "before_id": top["id"]})).json()
    assert all(x["id"] < top["id"] for x in older)
    # 插入记录不能回滚
    assert (await ed.post(f"{p}/history/{rs[1]['id']}/revert", json={"fields": ["name"], "version": 1})).status_code == 422


async def test_revert_other_tables(admin):
    from test_dom_common import mk_book, mk_chapter
    s = await setup_world(admin, "hi2")
    p, ed = s["p"], s["editor"]
    b = await mk_book(ed, p, "旧名", writing_rules=["甲"])
    r = await ed.put(f"{p}/books/{b['id']}", json={"name": "新名", "writing_rules": ["乙", "丙"]}, headers=v(b))
    b2 = r.json()
    h = (await ed.get(f"{p}/history", params={"tbl": "book", "row_id": b["id"], "limit": 1})).json()[0]
    r = await ed.post(f"{p}/history/{h['id']}/revert", json={"fields": ["name", "writing_rules"], "version": b2["version"]})
    assert r.status_code == 200, r.text
    assert r.json()["name"] == "旧名" and r.json()["writing_rules"] == ["甲"]
    c = await mk_chapter(ed, p, b["id"], title="原题")
    r = await ed.put(f"{p}/chapters/{c['id']}", json={"title": "新题"}, headers=v(c))
    h = (await ed.get(f"{p}/history", params={"tbl": "chapter", "row_id": c["id"], "limit": 1})).json()[0]
    assert "body_cipher" not in str(h["before"])
    r = await ed.post(f"{p}/history/{h['id']}/revert", json={"fields": ["title"], "version": r.json()["version"]})
    assert r.status_code == 200 and r.json()["title"] == "原题"
