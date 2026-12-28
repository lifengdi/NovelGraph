from test_dom_common import mk_book, mk_chapter, mk_entity, setup_world, uid, v


async def test_list_restore_purge(admin):
    s = await setup_world(admin, "tr")
    p, ed, vw, st, ow = s["p"], s["editor"], s["viewer"], s["stranger"], s["owner"]
    b = await mk_book(ed, p)
    ch = await mk_chapter(ed, p, b["id"], title="一")
    ch2 = await mk_chapter(ed, p, b["id"], title="二")
    a, c = await mk_entity(ed, p, "甲"), await mk_entity(ed, p, "乙")
    rel = (await ed.post(f"{p}/relations", json={"src": a["id"], "dst": c["id"], "type": "朋友", "years": [1, None]})).json()
    fs = (await ed.post(f"{p}/foreshadows", json={"title": "伏笔"})).json()
    from test_maps import img, upload
    m = (await upload(ed, p, "图", img())).json()
    feat = (await ed.post(f"{p}/maps/{m['id']}/features", json={"kind": "point", "coords": [1, 1], "name": "点"})).json()
    for path in (f"entities/{a['id']}", f"relations/{rel['id']}", f"chapters/{ch['id']}", f"foreshadows/{fs['id']}", f"map-features/{feat['id']}"):
        assert (await ed.delete(f"{p}/{path}")).status_code == 200, path
    t = (await vw.get(f"{p}/trash")).json()
    assert {x["kind"] for x in t} == {"entity", "relation", "chapter", "foreshadow", "map_feature"}
    assert all(x["days_left"] in (29, 30) for x in t)
    assert [x["label"] for x in t if x["kind"] == "entity"] == ["甲"]
    assert [x["kind"] for x in (await vw.get(f"{p}/trash", params={"kind": "chapter"})).json()] == ["chapter"]
    assert (await st.get(f"{p}/trash")).status_code == 404
    # 恢复：viewer 不行；章节删除时后面的章前移，恢复时再后移
    assert (await vw.post(f"{p}/trash/entity/{a['id']}/restore")).status_code == 403
    assert (await ed.get(f"{p}/chapters/{ch2['id']}")).json()["no"] == 1
    for kind, i in (("entity", a["id"]), ("relation", rel["id"]), ("chapter", ch["id"]), ("foreshadow", fs["id"]), ("map_feature", feat["id"])):
        r = await ed.post(f"{p}/trash/{kind}/{i}/restore")
        assert r.status_code == 200, (kind, r.text)
    assert (await ed.get(f"{p}/chapters/{ch2['id']}")).json()["no"] == 2
    assert (await vw.get(f"{p}/trash")).json() == []
    assert (await ed.post(f"{p}/trash/entity/{a['id']}/restore")).status_code == 404       # 不在回收站
    assert (await ed.post(f"{p}/trash/nothing/{a['id']}/restore")).status_code == 404
    # 彻底删除：只有 owner，且必须已在回收站
    assert (await ow.delete(f"{p}/trash/entity/{c['id']}")).status_code == 404
    await ed.delete(f"{p}/entities/{c['id']}")
    assert (await ed.delete(f"{p}/trash/entity/{c['id']}")).status_code == 403
    # 乙被关系引用着 → 409 并说明；先彻底删除关系（需要先放进回收站）再删实体
    r = await ow.delete(f"{p}/trash/entity/{c['id']}")
    assert r.status_code == 409 and r.json()["code"] == "referenced" and r.json()["details"]["referenced_by"] == "relation"
    await ed.delete(f"{p}/relations/{rel['id']}")
    assert (await ow.delete(f"{p}/trash/relation/{rel['id']}")).status_code == 200
    assert (await ow.delete(f"{p}/trash/entity/{c['id']}")).status_code == 200
    assert (await ed.get(f"{p}/trash")).json() == []
    # 超过 30 天不再出现
    from app import db
    from app.db import tx
    await ed.delete(f"{p}/foreshadows/{fs['id']}")
    async with tx("app", await uid(ow)) as conn:
        await db.execute(conn, "UPDATE foreshadow SET deleted_at = now() - interval '31 days' WHERE id = :i", i=fs["id"])
    assert (await ed.get(f"{p}/trash")).json() == []
    assert (await ed.post(f"{p}/trash/foreshadow/{fs['id']}/restore")).status_code == 404
