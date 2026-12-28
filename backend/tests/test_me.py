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
