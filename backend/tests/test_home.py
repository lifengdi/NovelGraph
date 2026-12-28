from test_dom_common import mk_book, mk_chapter, mk_entity, setup_world, uid


async def test_dashboard(admin):
    s = await setup_world(admin, "hm")
    p, ed, vw, st = s["p"], s["editor"], s["viewer"], s["stranger"]
    b = await mk_book(ed, p, "凡人")
    c1 = await mk_chapter(ed, p, b["id"], title="一")
    await ed.put(f"{p}/chapters/{c1['id']}/body", json={"body_plain": "一二三 四五", "body_rev": 1}, headers={"If-Match": str(c1["version"])})
    await mk_chapter(ed, p, b["id"], title="二")
    await mk_entity(ed, p, "甲")
    await mk_entity(ed, p, "乙")
    await mk_entity(ed, p, "法宝一", type_="法宝")
    assert (await st.get(f"{p}/dashboard")).status_code == 404
    j = (await vw.get(f"{p}/dashboard")).json()
    assert j["role"] == "viewer" and j["world"]["id"] == s["w"]
    assert j["stats"]["entities_by_type"] == {"人物": 2, "法宝": 1} and j["stats"]["chapters"] == 2 and j["stats"]["words"] == 5
    assert j["books"][0]["name"] == "凡人" and j["books"][0]["n_chapters"] == 2 and j["books"][0]["words"] == 5
    assert j["open_violations"] == 0 and j["pending_suggestions"] == 0
    assert j["foreshadows"] == {"open": 0, "paid": 0} and j["queued_tasks"] == 0 and j["sync_batches"] == []
    assert 0 < len(j["recent"]) <= 20 and j["recent"][0]["at"] >= j["recent"][-1]["at"]
    assert any(r["tbl"] == "entity" and r["label"] == "法宝一" for r in j["recent"])
    # 最近修改最多 20 条
    for i in range(25):
        await mk_entity(ed, p, f"批量{i}")
    assert len((await vw.get(f"{p}/dashboard")).json()["recent"]) == 20
