from conftest import make_user


async def test_me_settings(admin):
    u = await make_user(admin, "me_u1")
    r = await u.get("/me/settings")
    assert r.status_code == 200
    j = r.json()
    assert j["prefs"]["theme"] == "auto" and j["notify"]["ai_task"] is True and j["notify"]["foreshadow_due"] is False
    assert j["profile"]["nickname"] == "" and j["updated_at"] is None
    r = await u.put("/me/settings", json={"profile": {"nickname": "老张"}, "prefs": {"theme": "dark", "editor_font_size": 18}})
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["profile"]["nickname"] == "老张" and j["prefs"]["theme"] == "dark" and j["prefs"]["line_width"] == 720 and j["updated_at"]
    # 按键合并：只改一个键，别的保留；null = 恢复默认
    r = await u.put("/me/settings", json={"prefs": {"editor_font_size": 20}, "notify": {"foreshadow_due": True}})
    j = r.json()
    assert j["prefs"]["theme"] == "dark" and j["prefs"]["editor_font_size"] == 20 and j["notify"]["foreshadow_due"] is True
    r = await u.put("/me/settings", json={"prefs": {"theme": None}})
    assert r.json()["prefs"]["theme"] == "auto"
    # 校验
    assert (await u.put("/me/settings", json={"prefs": {"theme": "pink"}})).status_code == 422
    assert (await u.put("/me/settings", json={"prefs": {"editor_font_size": 2}})).status_code == 422
    assert (await u.put("/me/settings", json={"unknown": {}})).status_code == 422
    assert (await u.put("/me/settings", json={"prefs": {"nope": 1}})).status_code == 422
    # 各人互不可见
    other = await make_user(admin, "me_u2")
    assert (await other.get("/me/settings")).json()["profile"]["nickname"] == ""


async def test_me_delete_request_cancel(admin):
    u = await make_user(admin, "me_del1")
    pw = "me_del1-password-1"
    assert (await u.get("/me/delete")).json() == {"pending": None}
    assert (await u.delete("/me/delete")).status_code == 404
    assert (await u.post("/me/delete", json={"password": "wrong-password"})).status_code == 401
    r = await u.post("/me/delete", json={"password": pw})
    assert r.status_code == 200, r.text
    jid = r.json()["job_id"]
    # 重复申请：409 而不是唯一索引报 500
    r = await u.post("/me/delete", json={"password": pw})
    assert r.status_code == 409 and r.json()["code"] == "already_pending"
    p = (await u.get("/me/delete")).json()["pending"]
    assert p["job_id"] == jid and p["executes_at"] > p["created_at"]
    # 别人看不到我的申请
    other = await make_user(admin, "me_del2")
    assert (await other.get("/me/delete")).json() == {"pending": None}
    # 等待期内取消，之后可以重新申请
    assert (await u.delete("/me/delete")).status_code == 200
    assert (await u.get("/me/delete")).json() == {"pending": None}
    assert (await u.post("/me/delete", json={"password": pw})).status_code == 200
