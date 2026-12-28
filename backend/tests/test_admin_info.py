async def test_admin_info_has_sizes(admin):
    r = await admin.get("/admin/info")
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["db_size_bytes"] > 0 and j["object_store_bytes"] >= 0
    assert j["workers_online"] >= 0 and j["db_ok"] is True
    assert j["rate_limits"]["global_per_minute"] > 0


async def test_system_settings_scalar_roundtrip(admin):
    r = await admin.put("/admin/settings", json={"site_name": "测试站", "allow_register": False, "session_ttl_hours": 12,
                                                  "login_lock": {"attempts": 5, "minutes": 15}, "webhook_url": ""})
    assert r.status_code == 200, r.text
    j = (await admin.get("/admin/settings")).json()
    assert j["site_name"] == "测试站" and j["allow_register"] is False and j["login_lock"]["attempts"] == 5
    assert (await admin.put("/admin/settings", json={"nope": 1})).status_code == 422
    await admin.put("/admin/settings", json={"site_name": "NovelGraph"})
