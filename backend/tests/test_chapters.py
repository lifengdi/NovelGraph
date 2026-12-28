import base64
import os

from test_dom_common import mk_book, mk_chapter, setup_world, uid, v

b64 = lambda b: base64.b64encode(b).decode()  # noqa: E731


def cipher_body(rev, text="x", **kw):
    return {"body_cipher": b64(os.urandom(40)), "body_nonce": b64(os.urandom(12)), "key_version": 1, "body_rev": rev,
            "body_hash": f"h-{text}", "word_count": 1234, **kw}


async def test_chapter_meta_and_numbering(admin):
    s = await setup_world(admin, "ch")
    p, ed, vw, st = s["p"], s["editor"], s["viewer"], s["stranger"]
    b = await mk_book(ed, p)
    c1 = await mk_chapter(ed, p, b["id"], title="一", outline="大纲一", requirements=["多写对话"], target_words=3000, world_year=10)
    c2 = await mk_chapter(ed, p, b["id"], title="二")
    c3 = await mk_chapter(ed, p, b["id"], title="三")
    assert [c["no"] for c in (c1, c2, c3)] == [1, 2, 3] and c1["requirements"] == ["多写对话"]
    assert (await vw.post(f"{p}/chapters", json={"book_id": b["id"]})).status_code == 403
    assert (await st.get(f"{p}/chapters")).status_code == 404
    # 号被占用：不带 insert 409；带 insert 平移
    assert (await ed.post(f"{p}/chapters", json={"book_id": b["id"], "no": 2, "title": "插"})).status_code == 409
    ins = await mk_chapter(ed, p, b["id"], no=2, title="插入章", insert=True)
    nos = {c["title"]: c["no"] for c in (await ed.get(f"{p}/chapters", params={"book": b["id"]})).json()}
    assert nos == {"一": 1, "插入章": 2, "二": 3, "三": 4}
    # 改号撞车
    cur = (await ed.get(f"{p}/chapters/{c3['id']}")).json()
    assert (await ed.put(f"{p}/chapters/{c3['id']}", json={"no": 1}, headers=v(cur))).status_code == 409
    # 乐观锁
    cur = (await ed.get(f"{p}/chapters/{c1['id']}")).json()
    r = await ed.put(f"{p}/chapters/{c1['id']}", json={"hook": "悬念"}, headers=v(cur))
    assert r.status_code == 200 and r.json()["hook"] == "悬念" and r.json()["title"] == "一"
    assert (await ed.put(f"{p}/chapters/{c1['id']}", json={"hook": "x"}, headers=v(cur))).status_code == 409
    # 删除：后面的章前移
    assert (await ed.delete(f"{p}/chapters/{ins['id']}")).status_code == 200
    nos = {c["title"]: c["no"] for c in (await ed.get(f"{p}/chapters", params={"book": b["id"]})).json()}
    assert nos == {"一": 1, "二": 2, "三": 3}
    # 恢复：号被占用则把后面的整体后移
    assert (await ed.post(f"{p}/chapters/{ins['id']}/restore")).status_code == 200
    nos = {c["title"]: c["no"] for c in (await ed.get(f"{p}/chapters", params={"book": b["id"]})).json()}
    assert nos == {"一": 1, "插入章": 2, "二": 3, "三": 4}
    assert (await vw.delete(f"{p}/chapters/{c1['id']}")).status_code == 403


async def test_body_encrypted_revisions(admin):
    s = await setup_world(admin, "chb", encrypt=True)
    p, ed, vw = s["p"], s["editor"], s["viewer"]
    b = await mk_book(ed, p)
    c = await mk_chapter(ed, p, b["id"], title="一")
    assert c["word_count"] == 0
    # 加密世界不接受明文
    assert (await ed.put(f"{p}/chapters/{c['id']}/body", json={"body_plain": "明文", "body_rev": 1}, headers=v(c))).status_code == 422
    r = await ed.put(f"{p}/chapters/{c['id']}/body", json=cipher_body(1, "a"), headers=v(c))
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["body_rev"] == 1 and j["word_count"] == 1234 and j["revision_version"] == 1 and j["next_revision_version"] == 2
    got = (await vw.get(f"{p}/chapters/{c['id']}")).json()
    assert base64.b64decode(got["body_cipher"]) and len(base64.b64decode(got["body_nonce"])) == 12 and got["has_body"] is True
    assert got["body_plain"] is None
    # 乐观锁
    assert (await ed.put(f"{p}/chapters/{c['id']}/body", json=cipher_body(2, "b"), headers=v(c))).status_code == 409
    assert (await ed.put(f"{p}/chapters/{c['id']}/body", json=cipher_body(2, "b"))).status_code == 428
    # viewer 不能写
    assert (await vw.put(f"{p}/chapters/{c['id']}/body", json=cipher_body(2, "b"), headers=v(j))).status_code == 403
    # 自动保存：内容变化但距上一版 < 10 分钟 → 不留版
    r = await ed.put(f"{p}/chapters/{c['id']}/body", json=cipher_body(2, "b", autosave=True), headers=v(j))
    assert r.status_code == 200 and r.json()["revision_version"] is None
    j = r.json()
    # 手动保存：即使内容没变也留一版
    r = await ed.put(f"{p}/chapters/{c['id']}/body", json=cipher_body(2, "b"), headers=v(j))
    assert r.json()["revision_version"] == 2
    j = r.json()
    # body_rev 不能倒退
    r = await ed.put(f"{p}/chapters/{c['id']}/body", json=cipher_body(1, "c"), headers=v(j))
    assert r.status_code == 409 and r.json()["code"] == "stale_body_rev"
    revs = (await vw.get(f"{p}/chapters/{c['id']}/revisions")).json()
    assert [x["version"] for x in revs] == [2, 1]
    one = (await vw.get(f"{p}/chapters/{c['id']}/revisions/1")).json()
    assert one["body_cipher"] and one["body_plain"] is None
    assert (await vw.get(f"{p}/chapters/{c['id']}/revisions/9")).status_code == 404
    # 错误的 key_version → 数据库守卫 409
    bad = cipher_body(3, "d")
    bad["key_version"] = 7
    assert (await ed.put(f"{p}/chapters/{c['id']}/body", json=bad, headers=v(j))).status_code == 409


async def test_plain_world_autosave_gap(admin):
    from app import db
    from app.db import tx
    s = await setup_world(admin, "chp")
    p, ed = s["p"], s["editor"]
    b = await mk_book(ed, p)
    c = await mk_chapter(ed, p, b["id"])
    cur = c
    for i in range(1, 4):                                   # 明文世界：手动保存 3 次，每次都留一版
        r = await ed.put(f"{p}/chapters/{c['id']}/body", json={"body_plain": f"第{i}版 正文", "body_rev": i}, headers=v(cur))
        assert r.status_code == 200, r.text
        cur = r.json()
        assert cur["revision_version"] == i
    assert cur["word_count"] == len("第3版正文")
    got = (await ed.get(f"{p}/chapters/{c['id']}")).json()
    assert got["body_plain"] == "第3版 正文" and got["body_cipher"] is None
    # 自动保存：内容没变 → 不留
    r = await ed.put(f"{p}/chapters/{c['id']}/body", json={"body_plain": "第3版 正文", "body_rev": 3, "autosave": True}, headers=v(cur))
    assert r.json()["revision_version"] is None
    cur = r.json()
    # 内容变了但距上一版不足 10 分钟 → 不留
    r = await ed.put(f"{p}/chapters/{c['id']}/body", json={"body_plain": "改了", "body_rev": 4, "autosave": True}, headers=v(cur))
    assert r.json()["revision_version"] is None
    cur = r.json()
    # 把最近一版挪到 11 分钟前 → 内容变化的自动保存留一版
    async with tx("app", await uid(ed)) as conn:
        await db.execute(conn, "UPDATE chapter_revision SET created_at = now() - interval '11 minutes' WHERE chapter_id = :c", c=c["id"])
    r = await ed.put(f"{p}/chapters/{c['id']}/body", json={"body_plain": "又改了", "body_rev": 5, "autosave": True}, headers=v(cur))
    assert r.json()["revision_version"] == 4
    assert (await ed.get(f"{p}/chapters/{c['id']}/revisions/4")).json()["body_plain"] == "又改了"
    # 明文世界不接受密文
    assert (await ed.put(f"{p}/chapters/{c['id']}/body", json=cipher_body(6), headers=v(r.json()))).status_code == 422


async def test_prune_rules(admin):
    """修剪：最近 200 版 + 1 年内每天最新一版；更早的删除。直接插入修订后用 owner 身份修剪。"""
    from app import db
    from app.db import tx
    from app.services import revisions
    s = await setup_world(admin, "chr")
    p, ow = s["p"], s["owner"]
    b = await mk_book(ow, p)
    c = await mk_chapter(ow, p, b["id"])
    async with tx("app", await uid(ow)) as conn:
        await db.execute(conn, """INSERT INTO chapter_revision (world_id, chapter_id, version, body_plain, created_at) VALUES
              (:w, :c, 1, 'old', now() - interval '400 days'), (:w, :c, 2, 'old', now() - interval '400 days'),
              (:w, :c, 3, 'mid', now() - interval '100 days'), (:w, :c, 4, 'mid', now() - interval '100 days')""", w=s["w"], c=c["id"])
        await db.execute(conn, """INSERT INTO chapter_revision (world_id, chapter_id, version, body_plain, created_at)
                                  SELECT :w, :c, g, 'v' || g, now() - make_interval(mins => (264 - g)) FROM generate_series(5, 264) g""",
                         w=s["w"], c=c["id"])
        n = await revisions.prune_chapter(conn, c["id"])
        left = {r["version"] for r in await db.rows(conn, "SELECT version FROM chapter_revision WHERE chapter_id = :c", c=c["id"])}
    assert n > 0 and not ({1, 2, 3} & left) and 4 in left          # 400 天前的删；100 天前同一天只留最新的 4
    assert set(range(65, 265)) <= left                              # 最近 200 版全部保留
