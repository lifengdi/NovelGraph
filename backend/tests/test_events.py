import base64
import os

from test_dom_common import mk_book, mk_chapter, mk_entity, setup_world, v


async def _base(admin, tag):
    s = await setup_world(admin, tag)
    p, ed = s["p"], s["editor"]
    s["book"] = await mk_book(ed, p)
    s["ch"] = [await mk_chapter(ed, p, s["book"]["id"], title=f"章{i}") for i in (1, 2, 3)]
    s["han"] = await mk_entity(ed, p, "韩立")
    s["mo"] = await mk_entity(ed, p, "墨大夫")
    s["loc"] = await mk_entity(ed, p, "黄枫谷", type_="地点")
    return s


async def test_event_crud_roles(admin):
    s = await _base(admin, "ev")
    p, ed, vw, st = s["p"], s["editor"], s["viewer"], s["stranger"]
    ch = s["ch"]
    r = await ed.post(f"{p}/events", json={"chapter_id": ch[0]["id"], "title": "拜师", "location_id": s["loc"]["id"], "seq": 1,
                                           "roles": [{"entity_id": s["han"]["id"], "role": "主角"}, {"entity_id": s["mo"]["id"], "role": "师父"}]})
    assert r.status_code == 200, r.text
    ev = r.json()
    assert len(ev["roles"]) == 2 and ev["location_id"] == s["loc"]["id"]
    assert (await vw.post(f"{p}/events", json={"chapter_id": ch[0]["id"], "title": "x"})).status_code == 403
    assert (await st.get(f"{p}/events")).status_code == 404
    assert (await ed.post(f"{p}/events", json={"chapter_id": s["han"]["id"], "title": "x"})).status_code == 422   # 不是章节
    # 筛选
    assert len((await vw.get(f"{p}/events", params={"entity": s["han"]["id"]})).json()) == 1
    assert (await vw.get(f"{p}/events", params={"chapter": ch[1]["id"]})).json() == []
    assert len((await vw.get(f"{p}/events", params={"book": s["book"]["id"]})).json()) == 1
    # 乐观锁
    r = await ed.put(f"{p}/events/{ev['id']}", json={"title": "拜师礼"}, headers=v(ev))
    assert r.status_code == 200 and r.json()["title"] == "拜师礼" and len(r.json()["roles"]) == 2
    assert (await ed.put(f"{p}/events/{ev['id']}", json={"title": "旧"}, headers=v(ev))).status_code == 409
    # 参与者 upsert（M8）：删除后再写同一组合，复活而不是报主键冲突
    assert (await ed.put(f"{p}/events/{ev['id']}/roles", json={"entity_id": s["han"]["id"], "role": "主角"})).status_code == 200   # 幂等
    assert (await ed.delete(f"{p}/events/{ev['id']}/roles", params={"entity_id": s["han"]["id"], "role": "主角"})).status_code == 200
    assert len((await ed.get(f"{p}/events/{ev['id']}")).json()["roles"]) == 1
    assert (await ed.put(f"{p}/events/{ev['id']}/roles", json={"entity_id": s["han"]["id"], "role": "主角"})).status_code == 200
    assert len((await ed.get(f"{p}/events/{ev['id']}")).json()["roles"]) == 2
    # 软删除、恢复
    assert (await ed.delete(f"{p}/events/{ev['id']}")).status_code == 200
    assert (await ed.get(f"{p}/events/{ev['id']}")).status_code == 404
    assert (await ed.post(f"{p}/events/{ev['id']}/restore")).status_code == 200
    assert (await ed.get(f"{p}/events/{ev['id']}")).status_code == 200


async def test_event_summary_cipher_key_version(admin):
    s = await _base(admin, "evc")
    p, ed = s["p"], s["editor"]
    c = lambda: base64.b64encode(os.urandom(30)).decode()  # noqa: E731
    r = await ed.post(f"{p}/events", json={"chapter_id": s["ch"][0]["id"], "title": "x", "summary_cipher": c(),
                                           "summary_nonce": base64.b64encode(os.urandom(12)).decode(), "summary_key_version": 1})
    assert r.status_code == 200, r.text
    r = await ed.post(f"{p}/events", json={"chapter_id": s["ch"][0]["id"], "title": "y", "summary_cipher": c(),
                                           "summary_nonce": base64.b64encode(os.urandom(12)).decode(), "summary_key_version": 9})
    assert r.status_code == 409          # 密钥版本不对（数据库守卫）


async def test_entity_state_upsert(admin):
    s = await _base(admin, "es")
    p, ed, vw = s["p"], s["editor"], s["viewer"]
    body = {"entity_id": s["han"]["id"], "chapter_id": s["ch"][0]["id"], "attrs": {"境界": "炼气"}, "note": "初入"}
    assert (await vw.put(f"{p}/states", json=body)).status_code == 403
    assert (await ed.put(f"{p}/states", json=body)).status_code == 200
    body["attrs"] = {"境界": "炼气二层"}
    assert (await ed.put(f"{p}/states", json=body)).json()["attrs"] == {"境界": "炼气二层"}     # 同一章再写 = 更新
    assert (await ed.delete(f"{p}/states", params={"entity_id": s["han"]["id"], "chapter_id": s["ch"][0]["id"]})).status_code == 200
    assert (await vw.get(f"{p}/states", params={"entity": s["han"]["id"]})).json() == []
    assert (await ed.put(f"{p}/states", json=body)).status_code == 200                           # 软删除后可以再写（M8）
    assert len((await vw.get(f"{p}/states", params={"entity": s["han"]["id"]})).json()) == 1
    assert (await ed.put(f"{p}/states", json={**body, "entity_id": s["ch"][0]["id"]})).status_code == 422
    # 状态说明密文：密钥版本必须是当前版本
    nonce = base64.b64encode(os.urandom(12)).decode()
    cph = base64.b64encode(os.urandom(20)).decode()
    r = await ed.put(f"{p}/states", json={**body, "note_cipher": cph, "note_nonce": nonce, "note_key_version": 1})
    assert r.status_code == 200
    r = await ed.put(f"{p}/states", json={**body, "note_cipher": cph, "note_nonce": nonce, "note_key_version": 5})
    assert r.status_code == 409


async def test_appearance_merge_and_overlap(admin):
    s = await _base(admin, "ap")
    p, ed, vw = s["p"], s["editor"], s["viewer"]
    ids = {"entity_id": s["han"]["id"], "book_id": s["book"]["id"]}
    assert (await vw.put(f"{p}/appearances", json={**ids, "chapters": [1, 5]})).status_code == 403
    r = await ed.put(f"{p}/appearances", json={**ids, "chapters": [1, 5], "role_note": "主角"})
    assert [x["chapters"] for x in r.json()] == [[1, 5]]
    r = await ed.put(f"{p}/appearances", json={**ids, "chapters": [10, 12]})
    assert [x["chapters"] for x in r.json()] == [[1, 5], [10, 12]]
    # 相邻 [5,8) 与 [1,5) 合并；与 [10,12) 重叠的 [7,11) 把三段并成一段
    r = await ed.put(f"{p}/appearances", json={**ids, "chapters": [5, 8]})
    assert [x["chapters"] for x in r.json()] == [[1, 8], [10, 12]]
    r = await ed.put(f"{p}/appearances", json={**ids, "chapters": [7, 11], "role_note": "合并"})
    assert [x["chapters"] for x in r.json()] == [[1, 12]] and r.json()[0]["role_note"] == "合并"
    assert (await ed.put(f"{p}/appearances", json={**ids, "chapters": [3, 3]})).status_code == 422
    assert len((await vw.get(f"{p}/appearances", params={"entity": s["han"]["id"]})).json()) == 1
    assert (await ed.delete(f"{p}/appearances", params={"entity_id": s["han"]["id"], "book_id": s["book"]["id"], "chapter": 4})).status_code == 200
    assert (await vw.get(f"{p}/appearances", params={"entity": s["han"]["id"]})).json() == []
    # 软删除后可以再写同一区间
    assert (await ed.put(f"{p}/appearances", json={**ids, "chapters": [1, 12]})).status_code == 200
