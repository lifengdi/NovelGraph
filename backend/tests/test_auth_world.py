from conftest import make_user, new_client


async def test_setup_and_world(admin):
    r = await admin.get("/setup")
    assert r.status_code == 404
    r = await admin.get("/auth/session")
    assert r.json()["authenticated"] is True
    r = await admin.post("/worlds", json={"name": "青灯问道"})
    assert r.status_code == 200, r.text
    w = r.json()
    assert w["role"] == "owner" and w["settings"]["sync"]["mode"] == "review"
    r = await admin.get("/worlds")
    assert len(r.json()) == 1
    # 改名需要 If-Match
    r = await admin.put(f"/worlds/{w['id']}", json={"name": "x"})
    assert r.status_code == 428
    r = await admin.put(f"/worlds/{w['id']}", json={"name": "青灯问道·改"}, headers={"If-Match": str(w["version"])})
    assert r.status_code == 200 and r.json()["version"] == w["version"] + 1, r.text
    r = await admin.put(f"/worlds/{w['id']}", json={"name": "冲突"}, headers={"If-Match": str(w["version"])})
    assert r.status_code == 409


async def test_csrf_and_isolation(admin):
    bob = await make_user(admin, "bob")
    r = await bob.get("/worlds")
    assert r.json() == []
    bad = new_client()
    bad.cookies = bob.cookies
    r = await bad.post("/worlds", json={"name": "z"})
    assert r.status_code == 403 and r.json()["code"] == "csrf"
    r = await admin.get("/admin/users")
    assert r.status_code == 200
    r = await bob.get("/admin/users")
    assert r.status_code == 403


async def test_bad_login(admin):
    c = new_client()
    r = await c.post("/auth/login", json={"username": "admin", "password": "wrong-wrong"})
    assert r.status_code == 401
