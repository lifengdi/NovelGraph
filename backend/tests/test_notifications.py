from test_dom_common import setup_world


async def test_notifications(admin):
    s = await setup_world(admin, "nt")          # editor、viewer 接受邀请 → 每次通知 owner（admin）
    ow, ed = s["owner"], s["editor"]
    r = await ow.get("/notifications", params={"world": s["w"]})
    assert r.status_code == 200
    j = r.json()
    assert j["total"] == 2 and j["unread"] >= 2 and all(x["read_at"] is None and x["kind"] == "member_waiting_key" for x in j["items"])
    # 别人看不到
    assert (await ed.get("/notifications", params={"world": s["w"]})).json()["total"] == 0
    ids = [x["id"] for x in j["items"]]
    r = await ow.post("/notifications/read", json={"ids": [ids[0]]})
    assert r.status_code == 200 and r.json()["updated"] == 1
    # 未读优先：已读的排在后面
    items = (await ow.get("/notifications", params={"world": s["w"]})).json()["items"]
    assert items[-1]["id"] == ids[0] and items[-1]["read_at"] is not None
    assert [x["id"] for x in (await ow.get("/notifications", params={"world": s["w"], "unread": True})).json()["items"]] == [ids[1]]
    # 分页
    page = (await ow.get("/notifications", params={"world": s["w"], "limit": 1, "offset": 1})).json()
    assert len(page["items"]) == 1 and page["total"] == 2
    # 不能标记别人的通知
    ed_ids = (await ed.get("/notifications")).json()["items"]
    r = await ed.post("/notifications/read", json={"ids": ids})
    assert r.json()["updated"] == 0
    assert (await ow.post("/notifications/read", json={})).status_code == 422
    r = await ow.post("/notifications/read", json={"all": True})
    assert r.json()["unread"] == 0 and ed_ids is not None
