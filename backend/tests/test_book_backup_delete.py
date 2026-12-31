"""删除书（章节随书进回收站、随书恢复）与管理员删除、下载备份。"""
from __future__ import annotations

import uuid

import psycopg

from conftest import DBN, HOST, SUPER
from test_dom_common import mk_book, mk_chapter, setup_world, v

from app import storage


def owner_sql(q: str, *args):
    with psycopg.connect(f"postgresql://{SUPER}@{HOST}/{DBN}", autocommit=True) as c:
        c.execute("SET ROLE novel_owner")
        cur = c.execute(q, args or None)
        return cur.fetchall() if cur.description else None


def su(q: str, *args):
    with psycopg.connect(f"postgresql://{SUPER}@{HOST}/{DBN}", autocommit=True) as c:
        return c.execute(q, args).fetchall()


async def test_book_delete_takes_chapters_and_restore_brings_them_back(admin):
    s = await setup_world(admin, "bkdel")
    p, ed, vw, ow = s["p"], s["editor"], s["viewer"], s["owner"]
    keep = await mk_book(ed, p, "留着")
    b = await mk_book(ed, p, "要删")
    ch1 = await mk_chapter(ed, p, b["id"], title="一")
    ch2 = await mk_chapter(ed, p, b["id"], title="二")
    ch3 = await mk_chapter(ed, p, b["id"], title="三")
    other = await mk_chapter(ed, p, keep["id"], title="别的书")
    # 先单独删掉第三章：它不该跟着书恢复
    assert (await ed.delete(f"{p}/chapters/{ch3['id']}")).status_code == 200

    assert (await vw.delete(f"{p}/books/{b['id']}", headers=v(b))).status_code == 403
    assert (await ed.delete(f"{p}/books/{b['id']}", headers={"If-Match": "999"})).status_code == 409
    r = await ed.delete(f"{p}/books/{b['id']}", headers=v(b))
    assert r.status_code == 200 and r.json()["chapters"] == 2

    assert [x["id"] for x in (await ed.get(f"{p}/books")).json()] == [keep["id"]]
    home = (await ed.get(f"{p}/dashboard")).json()
    assert home["stats"]["chapters"] == 1 and [x["id"] for x in home["books"]] == [keep["id"]]
    assert [x["id"] for x in (await ed.get(f"{p}/chapters")).json()] == [other["id"]]
    # 回收站只列书（带随书删除的章数）和之前单独删的章，不逐章列出随书删的章
    t = (await vw.get(f"{p}/trash")).json()
    assert sorted((x["kind"], x["label"]) for x in t) == [("book", "要删"), ("chapter", "第3章 三")]
    assert next(x for x in t if x["kind"] == "book")["note"] == "2 章随书删除"
    # 单独恢复随书删除的章：提示先恢复书
    r = await ed.post(f"{p}/trash/chapter/{ch1['id']}/restore")
    assert r.status_code == 409 and r.json()["code"] == "dependency_deleted"
    # 有章节的书不能直接彻底删除
    r = await ow.delete(f"{p}/trash/book/{b['id']}")
    assert r.status_code == 409 and r.json()["details"]["chapters"] == 3

    r = await ed.post(f"{p}/trash/book/{b['id']}/restore")
    assert r.status_code == 200, r.text
    assert r.json()["object"]["chapters_restored"] == 2
    ids = {x["id"] for x in (await ed.get(f"{p}/chapters", params={"book": b["id"]})).json()}
    assert ids == {ch1["id"], ch2["id"]}
    assert [x["kind"] for x in (await vw.get(f"{p}/trash")).json()] == ["chapter"]

    # 空书可以彻底删除
    empty = await mk_book(ed, p, "空书")
    assert (await ed.delete(f"{p}/books/{empty['id']}", headers=v(empty))).json()["chapters"] == 0
    assert (await ow.delete(f"{p}/trash/book/{empty['id']}")).status_code == 200
    assert su("SELECT count(*) FROM book WHERE id = %s", empty["id"])[0][0] == 0


async def test_book_rename_and_reorder(admin):
    s = await setup_world(admin, "bkren")
    p, ed = s["p"], s["editor"]
    b = await mk_book(ed, p, "旧名", summary="简介")
    r = await ed.put(f"{p}/books/{b['id']}", json={"name": "新名", "seq": 5, "summary": "改过的简介"}, headers=v(b))
    assert r.status_code == 200, r.text
    assert (r.json()["name"], r.json()["seq"], r.json()["summary"]) == ("新名", 5, "改过的简介")
    assert (await ed.put(f"{p}/books/{b['id']}", json={"name": "再改"}, headers=v(b))).status_code == 409   # 旧版本号


async def test_admin_delete_and_download_backup(admin):
    s = await setup_world(admin, "bkup")
    ed = s["editor"]
    done, running, failed, used = (uuid.uuid4() for _ in range(4))
    key = f"backups/{done}.dump"
    storage.put(key, b"PGDMP-test-bytes")
    owner_sql("INSERT INTO job (id, kind, status, result_key, size_bytes, params) VALUES (%s, 'backup', 'done', %s, 16, '{\"manual\": true}')", done, key)
    owner_sql("INSERT INTO job (id, kind, status) VALUES (%s, 'backup', 'running')", running)
    owner_sql("INSERT INTO job (id, kind, status, error) VALUES (%s, 'backup', 'failed', 'boom')", failed)
    owner_sql("INSERT INTO job (id, kind, status, result_key) VALUES (%s, 'backup', 'done', 'backups/x.dump')", used)
    owner_sql("INSERT INTO job (id, kind, status, params) VALUES (%s, 'restore', 'queued', %s::jsonb)", uuid.uuid4(),
              f'{{"backup_id": "{used}", "target_db": "ng_restore_x"}}')

    lst = {str(x["id"]): x for x in (await admin.get("/admin/backups")).json()}
    assert lst[str(done)]["has_file"] is True and lst[str(used)]["has_file"] is False and lst[str(failed)]["has_file"] is False
    # 下载：只有管理员；成功的备份返回文件内容；失败的、没文件的 409
    assert (await ed.get(f"/admin/backups/{done}/download")).status_code == 403
    r = await admin.get(f"/admin/backups/{done}/download")
    assert r.status_code == 200 and r.content == b"PGDMP-test-bytes"
    assert r.headers["content-disposition"].startswith('attachment; filename="novelgraph-backup-') and r.headers["content-disposition"].endswith('.dump"')
    assert (await admin.get(f"/admin/backups/{failed}/download")).status_code == 409
    assert (await admin.get(f"/admin/backups/{used}/download")).status_code == 409        # 记录在、文件不在
    assert (await admin.get(f"/admin/backups/{uuid.uuid4()}/download")).status_code == 404
    assert su("SELECT count(*) FROM audit_log WHERE action = 'admin.backup_download' AND target = %s", str(done))[0][0] == 1

    # 删除：只有管理员；进行中的、正被恢复用的不能删
    assert (await ed.delete(f"/admin/backups/{done}")).status_code == 403
    assert (await admin.delete(f"/admin/backups/{running}")).status_code == 409
    assert (await admin.delete(f"/admin/backups/{used}")).status_code == 409
    assert (await admin.delete(f"/admin/backups/{done}")).status_code == 200
    assert not storage.exists(key)
    assert (await admin.delete(f"/admin/backups/{failed}")).status_code == 200
    assert (await admin.delete(f"/admin/backups/{done}")).status_code == 404
    ids = {x["id"] if isinstance(x["id"], str) else str(x["id"]) for x in (await admin.get("/admin/backups")).json()}
    assert str(done) not in ids and str(failed) not in ids and str(running) in ids
    assert su("SELECT count(*) FROM audit_log WHERE action = 'admin.backup_delete' AND target = %s", str(done))[0][0] == 1


async def test_backup_delete_function_is_admin_only(admin):
    """数据库层兜底：非管理员直接调函数被拒，业务连接没有执行权限。"""
    from app import db
    from analysis_helpers import uid
    s = await setup_world(admin, "bkfn")
    jid = uuid.uuid4()
    owner_sql("INSERT INTO job (id, kind, status) VALUES (%s, 'backup', 'failed')", jid)
    ed = await uid(s["editor"])
    async with db.tx("auth", ed) as c:
        try:
            await db.scalar(c, "SELECT admin_delete_backup(:j)", j=jid)
            raise AssertionError("非管理员不该能删备份")
        except Exception as e:  # noqa: BLE001
            assert getattr(getattr(e, "orig", None), "sqlstate", None) == "42501"
    async with db.tx("app", await uid(admin)) as c:
        try:
            await db.scalar(c, "SELECT admin_delete_backup(:j)", j=jid)
            raise AssertionError("业务连接不该有执行权限")
        except Exception as e:  # noqa: BLE001
            assert getattr(getattr(e, "orig", None), "sqlstate", None) == "42501"
    assert su("SELECT count(*) FROM job WHERE id = %s", jid)[0][0] == 1
    owner_sql("DELETE FROM job WHERE id = %s", jid)
