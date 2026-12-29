import io

from PIL import Image

from test_dom_common import mk_book, mk_entity, setup_world, v


def img(fmt="PNG", size=(120, 80)):
    b = io.BytesIO()
    Image.new("RGB", size, (200, 100, 50)).save(b, fmt)
    return b.getvalue()


async def upload(cl, p, name, data, fname="a.png", ctype="image/png", **form):
    return await cl.post(f"{p}/maps", data={"name": name, **form}, files={"file": (fname, data, ctype)})


async def test_layer_upload_download_parent(admin):
    s = await setup_world(admin, "mp")
    p, ed, vw, st = s["p"], s["editor"], s["viewer"], s["stranger"]
    r = await upload(ed, p, "人界", img())
    assert r.status_code == 200, r.text
    m = r.json()
    assert (m["width"], m["height"]) == (120, 80) and "image_key" not in m and m["image_url"].endswith(f"/maps/{m['id']}/image")
    for fmt, nm in (("JPEG", "a.jpg"), ("WEBP", "a.webp")):
        assert (await upload(ed, p, nm, img(fmt), nm, "image/x")).status_code == 200
    assert (await upload(ed, p, "gif", img("GIF"), "a.gif")).status_code == 422
    assert (await upload(ed, p, "txt", b"not an image")).status_code == 422
    assert (await upload(ed, p, "big", b"\x89PNG" + b"0" * (20 * 1024 * 1024 + 10))).status_code == 413
    assert (await upload(vw, p, "x", img())).status_code == 403
    assert (await st.get(f"{p}/maps")).status_code == 404
    # 下载：经鉴权，别人拿不到
    r = await vw.get(f"{p}/maps/{m['id']}/image")
    assert r.status_code == 200 and r.headers["content-type"] == "image/png" and Image.open(io.BytesIO(r.content)).size == (120, 80)
    assert (await st.get(f"{p}/maps/{m['id']}/image")).status_code == 404
    # 子图
    r = await upload(ed, p, "南境", img(size=(50, 50)), parent_id=m["id"])
    assert r.status_code == 200 and r.json()["parent_id"] == m["id"]
    sub = r.json()
    assert (await upload(ed, p, "坏", img(), parent_id="00000000-0000-0000-0000-000000000001")).status_code == 422
    # 成环
    r = await ed.put(f"{p}/maps/{m['id']}", json={"parent_id": sub["id"]}, headers=v(m))
    assert r.status_code == 422
    r = await ed.put(f"{p}/maps/{sub['id']}", json={"name": "南境·改"}, headers=v(sub))
    assert r.status_code == 200 and r.json()["name"] == "南境·改"
    assert (await ed.put(f"{p}/maps/{sub['id']}", json={"name": "旧"}, headers=v(sub))).status_code == 409
    # 有子图的不能删；子图删了才行；恢复
    assert (await ed.delete(f"{p}/maps/{m['id']}")).status_code == 409
    assert (await ed.delete(f"{p}/maps/{sub['id']}")).status_code == 200
    assert (await ed.delete(f"{p}/maps/{m['id']}")).status_code == 200
    assert (await ed.post(f"{p}/maps/{m['id']}/restore")).status_code == 200
    # 换底图
    cur = (await ed.get(f"{p}/maps/{m['id']}")).json()
    r = await ed.put(f"{p}/maps/{m['id']}/image", files={"file": ("b.png", img(size=(300, 200)), "image/png")}, headers=v(cur))
    assert r.status_code == 200 and (r.json()["width"], r.json()["height"]) == (300, 200)


async def test_features(admin):
    s = await setup_world(admin, "mpf")
    p, ed, vw = s["p"], s["editor"], s["viewer"]
    b = await mk_book(ed, p)
    han = await mk_entity(ed, p, "韩立")
    loc = await mk_entity(ed, p, "黄枫谷", type_="地点")
    m = (await upload(ed, p, "人界", img())).json()
    base = f"{p}/maps/{m['id']}/features"
    r = await ed.post(base, json={"kind": "point", "coords": [10, 20], "entity_id": loc["id"], "name": "黄枫谷"})
    assert r.status_code == 200, r.text
    pt = r.json()
    route = (await ed.post(base, json={"kind": "polyline", "coords": [[1, 1], [5, 5]], "entity_id": han["id"], "book_id": b["id"],
                                       "chapters": [1, 10], "style": {"color": "#f00"}})).json()
    poly = (await ed.post(base, json={"kind": "polygon", "coords": [[0, 0], [10, 0], [10, 10]], "name": "南境", "label_pos": [5, 5]})).json()
    assert poly["label_pos"] == [5, 5] and route["chapters"] == [1, 10]
    assert (await ed.post(base, json={"kind": "polyline", "coords": []})).status_code == 422
    one = await ed.post(base, json={"kind": "polyline", "coords": [[1, 1]]})       # 只有起点的路线（前端逐站添加）
    assert one.status_code == 200, one.text
    assert (await ed.delete(f"{p}/map-features/{one.json()['id']}")).status_code == 200
    assert (await ed.post(base, json={"kind": "polygon", "coords": [[1, 1], [2, 2]]})).status_code == 422
    assert (await ed.post(base, json={"kind": "circle", "coords": [1, 1]})).status_code == 422
    assert (await ed.post(base, json={"kind": "point", "coords": [1, 1], "chapters": [1, 2]})).status_code == 422   # 缺 book_id
    assert (await vw.post(base, json={"kind": "point", "coords": [1, 1]})).status_code == 403
    assert len((await vw.get(base)).json()) == 3
    assert len((await vw.get(base, params={"entity": han["id"]})).json()) == 1
    # 章节切片：第 20 章路线已结束
    assert len((await vw.get(base, params={"book": b["id"], "chapter": 5})).json()) == 3
    assert len((await vw.get(base, params={"book": b["id"], "chapter": 20})).json()) == 2
    # 乐观锁、软删除、恢复
    r = await ed.put(f"{p}/map-features/{pt['id']}", json={"coords": [11, 21]}, headers=v(pt))
    assert r.status_code == 200 and r.json()["coords"] == [11, 21]
    assert (await ed.put(f"{p}/map-features/{pt['id']}", json={"coords": [0, 0]}, headers=v(pt))).status_code == 409
    assert (await ed.delete(f"{p}/map-features/{pt['id']}")).status_code == 200
    assert len((await vw.get(base)).json()) == 2
    assert (await ed.post(f"{p}/map-features/{pt['id']}/restore")).status_code == 200
    assert len((await vw.get(base)).json()) == 3


async def test_blank_canvas_map(admin):
    import uuid as _u
    from conftest import make_user
    u = await make_user(admin, f"bm{_u.uuid4().hex[:6]}")
    w = (await u.post("/worlds", json={"name": "空白地图", "encrypt_body": False})).json()["id"]
    r = await u.post(f"/worlds/{w}/maps", data={"name": "草图", "width": "3000", "height": "2000"})
    assert r.status_code == 200, r.text
    m = r.json()
    assert m["has_image"] is False and m["image_url"] is None and (m["width"], m["height"]) == (3000, 2000)
    assert (await u.get(f"/worlds/{w}/maps/{m['id']}/image")).status_code == 404
    r = await u.post(f"/worlds/{w}/maps/{m['id']}/features", json={"kind": "point", "coords": [100, 200], "name": "青石镇"})
    assert r.status_code == 200, r.text
