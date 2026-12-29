"""关闭正文加密（迁移 012）：开始 → 逐项写回明文 → 结束；残留密文时不能结束；解密中拒绝新密文；取消的条件。"""
import base64
import os
import uuid

import psycopg

from conftest import make_user

HOST = os.environ.get("NG_TEST_PG", "127.0.0.1:55432")
DBN = os.environ.get("NG_TEST_DB", "ngtest")
SU = f"postgresql://postgres:devsuper@{HOST}/{DBN}"
B64 = lambda b: base64.b64encode(b).decode()  # noqa: E731


def sql(q, *a):
    with psycopg.connect(SU, autocommit=True) as c:
        cur = c.execute(q, a)
        return cur.fetchall() if cur.description else None


async def _world(admin):
    ow = await make_user(admin, f"dec{uuid.uuid4().hex[:6]}")
    w = (await ow.post("/worlds", json={"name": "密文世界", "encrypt_body": True})).json()
    b = (await ow.post(f"/worlds/{w['id']}/books", json={"name": "书"})).json()
    ch = (await ow.post(f"/worlds/{w['id']}/chapters", json={"book_id": b["id"], "no": 1, "title": "一"})).json()
    r = await ow.put(f"/worlds/{w['id']}/chapters/{ch['id']}/body", headers={"If-Match": str(ch["version"])},
                     json={"body_cipher": B64(b"x" * 40), "body_nonce": B64(b"n" * 12), "key_version": 1, "body_rev": 1, "body_hash": "h1"})
    assert r.status_code == 200, r.text
    return ow, w, ch


async def test_decrypt_flow(admin):
    ow, w, ch = await _world(admin)
    p = f"/worlds/{w['id']}"
    # 有正文时不能直接改开关
    cur = (await ow.get(p)).json()
    r = await ow.put(p, json={"encrypt_body": False}, headers={"If-Match": str(cur["version"])})
    assert r.status_code == 409
    assert (await ow.post(f"{p}/decrypt/begin")).status_code == 200
    todo = (await ow.get(f"{p}/decrypt/todo")).json()
    assert todo["decryption"] and [c["id"] for c in todo["chapters"]] == [ch["id"]]
    revs = todo["revisions"]
    # 还有密文时不能结束
    assert (await ow.post(f"{p}/decrypt/finish")).status_code == 409
    # 解密期间拒绝新密文
    cur = (await ow.get(f"{p}/chapters/{ch['id']}")).json()
    r = await ow.put(f"{p}/chapters/{ch['id']}/body", headers={"If-Match": str(cur["version"])},
                     json={"body_cipher": B64(b"y" * 40), "body_nonce": B64(b"n" * 12), "key_version": 1, "body_rev": 2, "body_hash": "h2"})
    assert r.status_code == 422      # 解密中按明文处理：只收 body_plain
    g = (await ow.get(f"{p}/decrypt/cipher/chapter/{ch['id']}")).json()
    assert g["cipher"] and g["nonce"]
    assert (await ow.put(f"{p}/decrypt/chapter/{ch['id']}", json={"text": "第一章正文", "body_hash": "hp"})).json()["updated"] == 1
    # 写入明文后不能取消
    assert (await ow.post(f"{p}/decrypt/cancel")).status_code == 409
    for rv in revs:
        r = await ow.put(f"{p}/decrypt/revision/{rv['chapter_id']}?b={rv['version']}", json={"text": "旧版正文"})
        assert r.json()["updated"] == 1
    assert (await ow.post(f"{p}/decrypt/finish")).status_code == 200
    wd = (await ow.get(p)).json()
    assert wd["encrypt_body"] is False and wd["decryption"] is None
    assert sql("SELECT count(*) FROM world_key WHERE world_id = %s", w["id"])[0][0] == 0
    body = (await ow.get(f"{p}/chapters/{ch['id']}")).json()
    assert body.get("body_plain") == "第一章正文"
    # 之后按明文世界保存
    r = await ow.put(f"{p}/chapters/{ch['id']}/body", headers={"If-Match": str(body["version"])}, json={"body_plain": "改过", "body_rev": 3})
    assert r.status_code == 200, r.text


async def test_decrypt_cancel_and_perms(admin):
    ow, w, ch = await _world(admin)
    p = f"/worlds/{w['id']}"
    ed = await make_user(admin, f"ed{uuid.uuid4().hex[:6]}")
    assert (await ed.post(f"{p}/decrypt/begin")).status_code in (403, 404)
    assert (await ow.post(f"{p}/decrypt/begin")).status_code == 200
    assert (await ow.post(f"{p}/decrypt/begin")).status_code == 409
    assert (await ow.post(f"{p}/rotation/begin")).status_code == 409    # 轮换与解密互斥
    assert (await ow.post(f"{p}/decrypt/cancel")).status_code == 200
    assert (await ow.get(p)).json()["decryption"] is None
