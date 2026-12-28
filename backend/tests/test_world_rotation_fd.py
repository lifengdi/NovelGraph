"""密钥轮换前端流程要用的读取与摘要重加密接口（fd/A）。"""
import base64
import os

from aihelp import sql1
from test_dom_common import mk_book, mk_chapter, mk_entity, setup_world, uid, v


def b64(n: int) -> str:
    return base64.b64encode(os.urandom(n)).decode()


async def test_rotation_read_and_reencrypt(admin):
    s = await setup_world(admin, "rot", encrypt=True)
    p, ow, ed, vw = s["p"], s["owner"], s["editor"], s["viewer"]
    book = await mk_book(ow, p)
    ch = await mk_chapter(ow, p, book["id"], title="一")
    r = await ow.put(f"{p}/chapters/{ch['id']}/body", json={"body_cipher": b64(40), "body_nonce": b64(12), "key_version": 1, "body_rev": 1,
                                                          "body_hash": "h", "word_count": 5}, headers=v(ch))
    assert r.status_code == 200, r.text
    sql1("UPDATE chapter SET summary_cipher = %s WHERE id = %s RETURNING 1", os.urandom(40), ch["id"])
    han = await mk_entity(ow, p, "韩立")
    r = await ow.post(f"{p}/events", json={"chapter_id": ch["id"], "title": "拜师", "summary_cipher": b64(30), "summary_nonce": b64(12), "summary_key_version": 1})
    assert r.status_code == 200, r.text
    eid = r.json()["id"]
    r = await ow.put(f"{p}/states", json={"entity_id": han["id"], "chapter_id": ch["id"], "attrs": {}, "note_cipher": b64(30), "note_nonce": b64(12), "note_key_version": 1})
    assert r.status_code == 200, r.text

    # 没有轮换时：重加密摘要被拒
    assert (await ow.put(f"{p}/rotation/chapters/{ch['id']}/summary", json={"cipher": b64(60), "key_version": 2})).status_code == 409
    assert (await ow.post(f"{p}/rotation/begin")).json()["to_version"] == 2
    todo = (await ow.get(f"{p}/rotation/todo")).json()
    assert [c["id"] for c in todo["chapters"]] == [ch["id"]] and len(todo["events"]) == 1 and len(todo["states"]) == 1

    # 读密文：只有所有者
    e = (await ow.get(f"{p}/rotation/events/{eid}")).json()
    assert e["key_version"] == 1 and len(base64.b64decode(e["summary_nonce"])) == 12 and base64.b64decode(e["summary_cipher"])
    st = (await ow.get(f"{p}/rotation/states/{han['id']}/{ch['id']}")).json()
    assert st["key_version"] == 1 and base64.b64decode(st["note_cipher"])
    assert (await ed.get(f"{p}/rotation/events/{eid}")).status_code == 403
    assert (await vw.get(f"{p}/rotation/states/{han['id']}/{ch['id']}")).status_code == 403

    # 摘要要等正文先换成新版本；版本号必须是目标版本
    assert (await ow.put(f"{p}/rotation/chapters/{ch['id']}/summary", json={"cipher": b64(60), "key_version": 2})).status_code == 409
    cur = (await ow.get(f"{p}/chapters/{ch['id']}")).json()
    r = await ow.put(f"{p}/chapters/{ch['id']}/body", json={"body_cipher": b64(40), "body_nonce": b64(12), "key_version": 2, "body_rev": 1,
                                                          "body_hash": "h2", "word_count": 5, "autosave": True}, headers=v(cur))
    assert r.status_code == 200, r.text
    assert (await ow.put(f"{p}/rotation/chapters/{ch['id']}/summary", json={"cipher": b64(60), "key_version": 1})).status_code == 409
    assert (await ow.put(f"{p}/rotation/chapters/{ch['id']}/summary", json={"cipher": b64(5), "key_version": 2})).status_code == 422
    assert (await ed.put(f"{p}/rotation/chapters/{ch['id']}/summary", json={"cipher": b64(60), "key_version": 2})).status_code == 403
    assert (await ow.put(f"{p}/rotation/chapters/{ch['id']}/summary", json={"cipher": b64(60), "key_version": 2})).status_code == 200
    assert (await ow.get(f"{p}/rotation/todo")).json()["chapters"] == []

    # 修订、事件、状态
    for x in (await ow.get(f"{p}/chapters/{ch['id']}/revisions")).json():
        if x["key_version"] != 2:
            assert (await ow.put(f"{p}/rotation/revisions/{ch['id']}/{x['version']}", json={"cipher": b64(40), "nonce": b64(12), "key_version": 2})).status_code == 200
    assert (await ow.put(f"{p}/rotation/events/{eid}", json={"cipher": b64(30), "nonce": b64(12), "key_version": 2})).status_code == 200
    assert (await ow.put(f"{p}/rotation/states/{han['id']}/{ch['id']}", json={"cipher": b64(30), "nonce": b64(12), "key_version": 2})).status_code == 200
    todo = (await ow.get(f"{p}/rotation/todo")).json()
    assert todo["chapters"] == [] and todo["revisions"] == [] and todo["events"] == [] and todo["states"] == []
    assert len(todo["members_without_key"]) == 3

    # 每个成员都有新版本密钥后才能结束
    assert (await ow.post(f"{p}/rotation/finish")).status_code == 409
    for cl in (ow, ed, vw):
        sql1("INSERT INTO user_public_key (user_id, key_no, ecdh_pub, sign_pub, fingerprint) VALUES (%s, 1, %s, %s, %s) ON CONFLICT DO NOTHING RETURNING 1",
             await uid(cl), os.urandom(65), os.urandom(65), "a" * 40)
        r = await ow.post(f"{p}/keys", json={"user_id": await uid(cl), "key_version": 2, "recipient_key_no": 1, "ephemeral_pub": b64(65),
                                           "wrapped_dek": b64(40), "wrapper_key_no": 1, "wrapper_fingerprint": "x" * 40, "signature": b64(64)})
        assert r.status_code == 200, r.text
    ms = {m["username"]: m for m in (await ow.get(f"{p}/members")).json()}
    assert all(m["has_new_key"] and not m["has_key"] and m["granted_key_no"] is None for m in ms.values())   # 新版本已有，旧版本（还是 v1）没有
    assert (await ow.post(f"{p}/rotation/finish")).status_code == 200
    ms = (await ow.get(f"{p}/members")).json()
    assert all(m["has_key"] and m["granted_key_no"] == 1 and not m["has_new_key"] for m in ms)
    assert (await ow.get(p)).json()["key_version"] == 2
