from test_dom_common import mk_book, mk_chapter, setup_world, v


async def test_book_crud(admin):
    s = await setup_world(admin, "bk")
    p, ed, vw, st = s["p"], s["editor"], s["viewer"], s["stranger"]
    b = await mk_book(ed, p, "凡人修仙传", core="一个凡人的修仙路", theme="逆天", main_line="修仙",
                      sub_lines=[{"name": "情感线", "desc": "南宫婉"}], writing_rules=["不水", "少用副词"])
    assert b["seq"] == 1 and b["writing_rules"] == ["不水", "少用副词"] and b["sub_lines"][0]["name"] == "情感线"
    b2 = await mk_book(ed, p, "续篇")
    assert b2["seq"] == 2
    assert (await vw.post(f"{p}/books", json={"name": "x"})).status_code == 403
    assert (await st.get(f"{p}/books")).status_code == 404
    await mk_chapter(ed, p, b["id"], title="一")
    lst = (await vw.get(f"{p}/books")).json()
    assert [x["name"] for x in lst] == ["凡人修仙传", "续篇"] and lst[0]["n_chapters"] == 1
    r = await ed.put(f"{p}/books/{b['id']}", json={"core": "新", "writing_rules": []}, headers=v(b))
    assert r.status_code == 200 and r.json()["core"] == "新" and r.json()["writing_rules"] == []
    assert r.json()["theme"] == "逆天"
    assert (await ed.put(f"{p}/books/{b['id']}", json={"core": "旧"}, headers=v(b))).status_code == 409
    assert (await ed.put(f"{p}/books/{b['id']}", json={"core": "旧"})).status_code == 428
    # 软删除与恢复
    assert (await ed.delete(f"{p}/books/{b2['id']}")).status_code == 200
    assert [x["name"] for x in (await ed.get(f"{p}/books")).json()] == ["凡人修仙传"]
    assert (await ed.get(f"{p}/books/{b2['id']}")).status_code == 404
    assert (await ed.post(f"{p}/books/{b2['id']}/restore")).status_code == 200
    assert len((await ed.get(f"{p}/books")).json()) == 2
