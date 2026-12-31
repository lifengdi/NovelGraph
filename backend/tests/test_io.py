"""导入导出：books/ 目录解析、预览三类、提交与版本比较、导出再导回幂等、下载鉴权、限流、任务状态走 cron 身份。"""
import io
import json
import uuid
import zipfile
from pathlib import Path

import networkx as nx
import pytest
from analysis_helpers import Seed, mkworld, su, uid
from conftest import make_user
from openpyxl import load_workbook

from app import db
from app.services import importer

BOOKS = Path("/Users/bjsttlp176/WorkSpace/ClaudeProject/books_v1_备份")   # 原稿快照；books/ 会随写作变化


def books_zip() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for f in sorted(BOOKS.rglob("*.md")):
            z.writestr(str(f.relative_to(BOOKS)), f.read_text(encoding="utf-8"))
    return buf.getvalue()


async def upload(client, w, name, data: bytes):
    return await client.post(f"/worlds/{w}/import", files={"file": (name, data)})


async def count(s, table):
    return (await s.run(f"SELECT count(*) AS n FROM {table} WHERE world_id = :w AND deleted_at IS NULL", w=s.w))[0]["n"]


@pytest.mark.skipif(not BOOKS.exists(), reason="没有 books/ 测试数据")
async def test_import_books_dir_preview_commit_idempotent(admin):
    w = await mkworld(admin, "导入-books")
    s = Seed(await uid(admin), w)
    r = await upload(admin, w, "books.zip", books_zip())
    assert r.status_code == 200, r.text
    job = r.json()
    assert job["status"] == "done" and job["kind"] == "import" and job["params"]["entities"] > 100          # cron 身份把任务改成了 done
    assert "result_key" not in job

    pv = (await admin.get(f"/worlds/{w}/import/{job['id']}")).json()["preview"]
    assert pv["summary"]["new"] == pv["summary"]["entities"] > 100 and pv["summary"]["unparsed"] > 0
    items = {(i["type"], i["name"]): i for i in pv["items"]}
    assert items[("势力", "青岚宗")]["status"] == "new" and ("人物", "沈砚") in items and ("境界", "筑基") in items
    assert any(u["file"].endswith("08_细纲_前50章.md") or u["reason"] for u in pv["unparsed"])

    r = await admin.post(f"/worlds/{w}/import/{job['id']}/commit", json={"default": "auto"})
    assert r.status_code == 200, r.text
    assert r.json()["created"] == pv["summary"]["entities"]
    n = await count(s, "entity")
    assert n == pv["summary"]["entities"]
    row = (await s.run("SELECT attrs, tags, search_tsv IS NOT NULL AS ix FROM entity WHERE world_id = :w AND name = '青岚宗'", w=w))[0]
    assert row["attrs"]["性质"] == "正道小宗" and row["ix"] and row["tags"]
    # 再提交同一任务：不允许
    assert (await admin.post(f"/worlds/{w}/import/{job['id']}/commit", json={})).status_code == 409

    # 同一批文件再导一次：全部 unchanged，提交不产生任何写入（幂等）
    job2 = (await upload(admin, w, "books.zip", books_zip())).json()
    pv2 = (await admin.get(f"/worlds/{w}/import/{job2['id']}")).json()["preview"]
    assert pv2["summary"]["unchanged"] == pv2["summary"]["entities"] and pv2["summary"]["new"] == 0
    res = (await admin.post(f"/worlds/{w}/import/{job2['id']}/commit", json={})).json()
    assert res["created"] == 0 and res["merged"] == 0
    assert await count(s, "entity") == n
    j = (await admin.get(f"/jobs/{job2['id']}")).json()
    assert j["params"]["committed"]["created"] == 0


async def test_import_preview_duplicates_conflicts_and_versions(admin):
    w = await mkworld(admin, "导入-冲突")
    s = Seed(await uid(admin), w)
    shen = await s.entity("人物", "沈砚", {"灵根": "天灵根", "出身": "青石镇"})
    await s.entity("势力", "玄冥东南分舵第一号点")
    people = """# 人物卡

## 一、主角

### 沈砚

| 项目 | 内容 |
|---|---|
| 灵根 | 伪四灵根 |
| 出身 | 青石镇 |
| 首次登场 | 第 3 章 |
"""
    sects = """# 势力表

## 一、南境

| 势力 | 性质 | 备注 |
|---|---|---|
| 玄冥东南分舵第二号点 | 魔道 | 第 12 章出场 |
| 全新宗门 | 正道 | — |
"""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("06_人物卡.md", people)
        z.writestr("04_势力表.md", sects)
    job = (await upload(admin, w, "x.zip", buf.getvalue())).json()
    pv = (await admin.get(f"/worlds/{w}/import/{job['id']}")).json()["preview"]
    it = {i["name"]: i for i in pv["items"]}
    assert it["沈砚"]["status"] == "conflict" and {d["field"] for d in it["沈砚"]["diffs"]} == {"attrs.灵根", "attrs.首次登场", "tags"}
    assert it["玄冥东南分舵第二号点"]["status"] == "duplicate" and it["玄冥东南分舵第二号点"]["similar"][0]["name"] == "玄冥东南分舵第一号点"
    assert it["全新宗门"]["status"] == "new" and it["全新宗门"]["action"] == "create"
    assert pv["summary"]["conflict"] == 1 and pv["summary"]["duplicate"] == 1 and pv["summary"]["new"] == 1
    book = await s.book("卷一")
    bad = (await admin.get(f"/worlds/{w}/import/{job['id']}", params={"status": "new"})).json()["preview"]["items"]
    assert [i["name"] for i in bad] == ["全新宗门"]

    # 版本比较（R26）：预览之后别人改了沈砚 -> 整批回滚，什么都没写
    cur = it["沈砚"]["existing"]["version"]
    await s.run("UPDATE entity SET summary = '被别人改了' WHERE id = :e", e=shen)
    r = await admin.post(f"/worlds/{w}/import/{job['id']}/commit",
                         json={"actions": {str(it["沈砚"]["idx"]): {"action": "merge", "version": cur}}, "book": str(book)})
    assert r.status_code == 409 and r.json()["code"] == "version_conflict" and r.json()["details"]["conflicts"][0]["current"] == cur + 1
    assert await count(s, "entity") == 2
    # 任务没有被标成已提交，可以重试；这次逐条指定：沈砚合并、疑似重复的创建、新宗门默认创建
    r = await admin.post(f"/worlds/{w}/import/{job['id']}/commit",
                         json={"actions": {str(it["沈砚"]["idx"]): {"action": "merge", "version": cur + 1, "fields": ["attrs.灵根"]},
                                           str(it["玄冥东南分舵第二号点"]["idx"]): "create"}, "book": str(book)})
    assert r.status_code == 200, r.text
    assert r.json()["created"] == 2 and r.json()["merged"] == 1
    attrs = (await s.run("SELECT attrs FROM entity WHERE id = :e", e=shen))[0]["attrs"]
    assert attrs["灵根"] == "伪四灵根" and "首次登场" not in attrs            # 只合并了指定字段
    ap = await s.run("SELECT lower(chapters) AS lo FROM appearance WHERE world_id = :w", w=w)
    assert [a["lo"] for a in ap] == [12]                                      # "第 12 章" 锚点 -> appearance
    # 权限：viewer 不能导入
    bob = await make_user(admin, "import_viewer")
    su("INSERT INTO world_member (world_id, user_id, role) VALUES (%s, %s, 'viewer')", w, await uid(bob))
    assert (await upload(bob, w, "a.md", b"# x")).status_code == 403
    assert (await upload(admin, w, "bad.json", b"{not json")).status_code == 422
    assert (await upload(admin, w, "bad.zip", b"notzip")).status_code == 422


async def _mini_world(admin, name):
    w = await mkworld(admin, name)
    s = Seed(await uid(admin), w)
    book = await s.book("青灯问道")
    a = await s.entity("人物", "沈砚", {"灵根": "伪四灵根", "年龄": 21}, ["沈青"], "资质平庸的山村少年", ["主角"])
    b = await s.entity("人物", "云鹤真人", {"境界": "结丹后期"})
    sect = await s.entity("势力", "青岚宗", {"性质": "正道"}, summary="第一宗门")
    await s.relation(b, a, "师徒", book, "[8,236)")
    await s.relation(a, sect, "所属", None, None, "[100,200)")
    return w, s, book


async def editor(admin, w, name):
    u = await make_user(admin, name)
    su("INSERT INTO world_member (world_id, user_id, role) VALUES (%s, %s, 'editor')", w, await uid(u))
    return u


async def _export(client, w, fmt, **kw):
    r = await client.post(f"/worlds/{w}/export", json={"format": fmt, **kw})
    assert r.status_code == 200, r.text
    job = r.json()
    assert job["status"] == "done" and job["has_file"] and job["size_bytes"] > 0
    d = await client.get(f"/jobs/{job['id']}/download")
    assert d.status_code == 200
    return job, d


@pytest.mark.parametrize("fmt", ["markdown", "json", "csv"])
async def test_export_then_import_is_idempotent(admin, fmt):
    w, s, book = await _mini_world(admin, f"导出-{fmt}")
    job, d = await _export(admin, w, fmt)
    assert "attachment" in d.headers["content-disposition"]
    if fmt == "markdown":
        z = zipfile.ZipFile(io.BytesIO(d.content))
        text = z.read("人物/沈砚.md").decode()
        assert text.startswith("---\nid: ") and "type: 人物" in text and "\nversion: " in text and "资质平庸的山村少年" in text
        assert "relations:" in z.read("人物/云鹤真人.md").decode() and '[8,236)' in z.read("人物/云鹤真人.md").decode()
        assert "_meta.yaml" in z.namelist()
    # 导回同一个世界：全部 unchanged，关系已存在，提交后什么都没变（含版本号）
    before = await s.run("SELECT id, version FROM entity WHERE world_id = :w ORDER BY id", w=w)
    ext = {"markdown": "x.zip", "json": "x.json", "csv": "x.zip"}[fmt]
    up = (await upload(admin, w, ext, d.content)).json()
    assert up["status"] == "done", up
    pv = (await admin.get(f"/worlds/{w}/import/{up['id']}")).json()["preview"]
    assert pv["summary"]["unchanged"] == pv["summary"]["entities"] == 3, pv["summary"]
    assert {r["status"] for r in pv["relations"]} == {"exists"} and len(pv["relations"]) == 2
    res = (await admin.post(f"/worlds/{w}/import/{up['id']}/commit", json={})).json()
    assert (res["created"], res["merged"], res["relations"]["created"]) == (0, 0, 0)
    assert await s.run("SELECT id, version FROM entity WHERE world_id = :w ORDER BY id", w=w) == before
    assert await count(s, "relation") == 2

    # 导进另一个空世界：ID 在别的世界已被占用，换新 ID，但名字、属性、关系都在
    w2 = await mkworld(admin, f"导入目标-{fmt}")
    s2 = Seed(await uid(admin), w2)
    book2 = await s2.book("青灯问道")
    up = (await upload(admin, w2, ext, d.content)).json()
    pv = (await admin.get(f"/worlds/{w2}/import/{up['id']}")).json()["preview"]
    assert pv["summary"]["new"] == 3
    res = (await admin.post(f"/worlds/{w2}/import/{up['id']}/commit", json={})).json()
    assert res["created"] == 3 and res["relations"]["created"] == 2, res
    rows = await s2.run("SELECT name, attrs, aliases, tags FROM entity WHERE world_id = :w ORDER BY name", w=w2)
    shen = next(r for r in rows if r["name"] == "沈砚")
    assert str(shen["attrs"]["灵根"]) == "伪四灵根" and str(shen["attrs"]["年龄"]) == "21" and shen["aliases"] == ["沈青"] and shen["tags"] == ["主角"]
    rel = await s2.run("""SELECT s.name AS src, d.name AS dst, r.type, r.book_id, r.chapters, r.years FROM relation r
                          JOIN entity s ON s.id = r.src JOIN entity d ON d.id = r.dst WHERE r.world_id = :w ORDER BY r.type""", w=w2)
    assert [(r["src"], r["dst"], r["type"]) for r in rel] == [("云鹤真人", "沈砚", "师徒"), ("沈砚", "青岚宗", "所属")]
    assert rel[0]["book_id"] == book2 and (rel[0]["chapters"].lower, rel[0]["chapters"].upper) == (8, 236)
    assert rel[1]["book_id"] is None and (rel[1]["years"].lower, rel[1]["years"].upper) == (100, 200)


async def test_export_other_formats_and_book_filter(admin):
    w, s, book = await _mini_world(admin, "导出-其他")
    u = await editor(admin, w, "export_other_editor")
    _, d = await _export(u, w, "xlsx")
    wb = load_workbook(io.BytesIO(d.content))
    assert set(wb.sheetnames) == {"人物", "势力", "关系"} and wb["人物"].max_row == 3
    _, d = await _export(u, w, "graphml")
    g = nx.read_graphml(io.BytesIO(d.content))
    assert g.number_of_nodes() == 3 and g.number_of_edges() == 2
    _, d = await _export(u, w, "cypher")
    txt = d.text
    assert txt.count("CREATE (:Entity:") == 3 and "-[:`师徒` {" in txt and "'青岚宗'" in txt
    job, d = await _export(u, w, "json")
    data = d.json()
    assert data["format"] == "novelgraph-json" and len(data["entities"]) == 3 and len(data["relations"]) == 2 and "body_plain" not in json.dumps(data)
    # 按书导出：书内关系 + 全局关系
    other = await s.book("别的书", 2)
    job, d = await _export(u, w, "csv", book=str(other))
    z = zipfile.ZipFile(io.BytesIO(d.content))
    assert z.read("relations.csv").decode("utf-8-sig").count("\n") == 2            # 表头 + 全局关系"所属"；书内关系"师徒"不在这本书里
    assert "云鹤真人" not in z.read("人物.csv").decode("utf-8-sig") and "沈砚" in z.read("人物.csv").decode("utf-8-sig")
    assert (await u.post(f"/worlds/{w}/export", json={"format": "csv", "book": str(uuid.uuid4())})).status_code == 404
    assert (await u.post(f"/worlds/{w}/export", json={"format": "docx"})).status_code == 422


async def test_download_auth_and_job_list(admin):
    w, s, book = await _mini_world(admin, "导出-鉴权")
    bob = await make_user(admin, "export_editor")
    bid = await uid(bob)
    su("INSERT INTO world_member (world_id, user_id, role) VALUES (%s, %s, 'editor')", w, bid)
    job, d = await _export(bob, w, "json")
    out = await make_user(admin, "export_outsider")
    assert (await out.get(f"/jobs/{job['id']}/download")).status_code == 404
    assert (await out.get(f"/jobs/{job['id']}")).status_code == 404
    assert (await bob.get(f"/jobs/{job['id']}/download")).status_code == 200
    assert job["id"] in [j["id"] for j in (await bob.get("/jobs", params={"world": str(w), "kind": "export"})).json()]
    assert "result_key" not in (await bob.get(f"/jobs/{job['id']}")).json()
    # 世界 owner 能看别人的任务；被移除成员后（H4）原发起人不能再下载
    assert (await admin.get(f"/jobs/{job['id']}")).status_code == 200
    su("DELETE FROM world_member WHERE world_id = %s AND user_id = %s", w, bid)
    assert (await bob.get(f"/jobs/{job['id']}/download")).status_code == 404
    # 过期
    ed2 = await editor(admin, w, "export_auth_editor2")
    j2, _ = await _export(ed2, w, "cypher")
    su("UPDATE job SET expires_at = now() - interval '1 hour' WHERE id = %s", uuid.UUID(j2["id"]))
    assert (await admin.get(f"/jobs/{j2['id']}/download")).status_code == 410
    # 业务连接不能自己改任务状态（008）：这就是状态更新必须走 cron 身份的原因
    async with db.tx("app", await uid(ed2)) as c:       # 发起人自己也改不了
        with pytest.raises(Exception):
            await db.execute(c, "UPDATE job SET status = 'done', result_key = 'worlds/x' WHERE id = :j", j=j2["id"])


async def test_export_rate_limit(admin):
    w, s, book = await _mini_world(admin, "导出-限流")
    u = await make_user(admin, "export_limited")
    su("INSERT INTO world_member (world_id, user_id, role) VALUES (%s, %s, 'editor')", w, await uid(u))
    codes = [(await u.post(f"/worlds/{w}/export", json={"format": "cypher"})).status_code for _ in range(11)]
    assert codes == [200] * 10 + [429]


async def test_large_import_is_left_for_cron(admin, monkeypatch):
    from ops import cron
    monkeypatch.setattr(importer, "SYNC_LIMIT_BYTES", 0)
    w = await mkworld(admin, "导入-排队")
    job = (await upload(admin, w, "a.md", "# 势力表\n\n| 势力 | 性质 |\n|---|---|\n| 青岚宗 | 正道 |\n".encode())).json()
    assert job["status"] == "queued"
    assert (await admin.get(f"/worlds/{w}/import/{job['id']}")).json()["preview"] is None
    await cron.run_queued_jobs()
    pv = (await admin.get(f"/worlds/{w}/import/{job['id']}")).json()
    assert pv["job"]["status"] == "done" and pv["preview"]["summary"]["new"] == 1


async def test_json_package_with_outline_keeps_order(admin):
    """JSON 包带书与大纲：书自动建，卷/分段/章纲/伏笔/出场写入；设定库按包里的顺序排；再导一次不重复。"""
    w = await mkworld(admin, "导入-大纲包")
    names = ["沈砚", "林栖梧", "青灯", "青石镇", "云鹤真人", "青岚宗"]
    pkg = {
        "entities": [{"type": "人物" if i in (0, 1, 4) else "地点", "name": n, "summary": f"{n}简介"} for i, n in enumerate(names)],
        "relations": [{"src": "a", "dst": "b", "type": "道侣", "book_id": "bk", "chapters": [30, None]}],
        "books": [{
            "id": "bk", "name": "测试书", "core": "一句话", "theme": "主题", "main_line": "主线",
            "sub_lines": [{"name": "情感线", "desc": "说明"}], "writing_rules": ["规则一"],
            "volumes": [{"seq": 1, "name": "第一卷", "chapters": [1, 51], "goal": "活下去", "hook": "钩子",
                         "arcs": [{"name": "开篇", "chapters": [1, 11], "summary": "摘要"}]},
                        {"seq": 2, "name": "第二卷", "chapters": [51, 101]}],
            "chapters": [{"no": 1, "volume": 1, "title": "青灯", "outline": "沈砚拾灯", "hook": "灯亮了", "requirements": ["节奏快"]},
                         {"no": 2, "volume": 1, "title": "残念", "outline": "第一缕残念"}],
            "foreshadows": [{"title": "青灯来历", "importance": "核心", "plant_chapter": 1, "due_chapter": 900,
                             "entities": ["沈砚", "青灯", "不存在"], "steps": [{"chapter_no": 1, "kind": "plant", "note": "灯"}]}],
            "appearances": [{"entity": "沈砚", "chapters": [1, None]}, {"entity": "林栖梧", "chapters": [30, None]}],
        }],
    }
    pkg["entities"][0]["id"], pkg["entities"][1]["id"] = None, None
    # 关系用名字引用：src/dst 为空时走名字
    pkg["relations"] = [{"src_name": "沈砚", "dst_name": "林栖梧", "type": "宿敌", "book": "测试书", "chapters": [30, None]},
                        {"src_name": "青岚宗", "dst_name": "青石镇", "type": "位于"}]
    pkg["relation_types"] = [{"name": "宿敌", "symmetric": True, "temporal": True, "color": "#aa0000"}, {"name": "师徒"}]
    data = json.dumps(pkg, ensure_ascii=False).encode()
    job = (await upload(admin, w, "pkg.json", data)).json()
    pv = (await admin.get(f"/worlds/{w}/import/{job['id']}")).json()["preview"]
    assert pv["summary"]["outline"] == {"books": 1, "volumes": 2, "arcs": 1, "chapters": 2, "foreshadows": 1, "appearances": 2}
    r = await admin.post(f"/worlds/{w}/import/{job['id']}/commit", json={"default": "auto"})
    assert r.status_code == 200, r.text
    o = r.json()["outline"]
    assert (o["books_created"], o["volumes"], o["arcs"], o["chapters"], o["foreshadows"], o["appearances"]) == (1, 2, 1, 2, 1, 2)
    assert o["unresolved_entities"] == 1
    assert r.json()["relation_types_added"] == 1
    assert r.json()["relations"]["created"] == 2, r.json()["relations"]
    rts = {t["name"]: t for t in (await admin.get(f"/worlds/{w}/relation-types")).json()}
    assert rts["宿敌"]["symmetric"] is True and rts["师徒"]["symmetric"] is False
    lst = (await admin.get(f"/worlds/{w}/entities", params={"limit": 50})).json()
    assert [e["name"] for e in lst] == names
    books = (await admin.get(f"/worlds/{w}/books")).json()
    assert books[0]["name"] == "测试书" and books[0]["core"] == "一句话" and books[0]["writing_rules"] == ["规则一"]
    bid = books[0]["id"]
    vols = (await admin.get(f"/worlds/{w}/outline/volumes", params={"book": bid})).json()
    assert [v["name"] for v in vols] == ["第一卷", "第二卷"]
    chs = (await admin.get(f"/worlds/{w}/chapters", params={"book": bid})).json()
    assert [c["title"] for c in chs] == ["青灯", "残念"] and chs[0]["hook"] == "灯亮了"
    fs = (await admin.get(f"/worlds/{w}/foreshadows")).json()
    assert len(fs) == 1 and fs[0]["importance"] == "核心"
    # 再导一次：设定按名字归为 unchanged，书和大纲都不重复
    job2 = (await upload(admin, w, "pkg.json", data)).json()
    r2 = await admin.post(f"/worlds/{w}/import/{job2['id']}/commit", json={"default": "auto"})
    assert r2.status_code == 200, r2.text
    o2 = r2.json()["outline"]
    assert (o2["books_created"], o2["volumes"], o2["chapters"], o2["foreshadows"], o2["appearances"]) == (0, 0, 0, 0, 0)
    assert o2["chapters_skipped"] == 2 and o2["foreshadows_skipped"] == 1 and r2.json()["relation_types_added"] == 0
    assert len((await admin.get(f"/worlds/{w}/books")).json()) == 1


async def test_json_package_chapter_body_plain_world_only(admin):
    """章节正文：不加密的世界写入正文和第 1 版修订；加密世界跳过正文，只写章纲。"""
    pkg = {"entities": [{"type": "人物", "name": "沈砚"}],
           "books": [{"name": "正文书", "chapters": [{"no": 1, "title": "雾", "outline": "纲", "body": "第一段。\n\n第二段。"},
                                                    {"no": 2, "title": "崖", "outline": "纲二"}]}]}
    data = json.dumps(pkg, ensure_ascii=False).encode()
    for enc, want in ((False, 1), (True, 0)):
        r = await admin.post("/worlds", json={"name": f"正文导入-{enc}", "encrypt_body": enc})
        if r.status_code != 200:
            pytest.skip(r.text)
        w = r.json()["id"]
        job = (await upload(admin, w, "p.json", data)).json()
        res = (await admin.post(f"/worlds/{w}/import/{job['id']}/commit", json={})).json()
        assert res["outline"]["bodies"] == want and res["outline"]["bodies_skipped"] == 1 - want, res
        bid = (await admin.get(f"/worlds/{w}/books")).json()[0]["id"]
        ch = (await admin.get(f"/worlds/{w}/chapters", params={"book": bid})).json()[0]
        full = (await admin.get(f"/worlds/{w}/chapters/{ch['id']}")).json()
        if not enc:
            assert full["body_plain"] == "第一段。\n\n第二段。" and full["word_count"] == 8
            revs = (await admin.get(f"/worlds/{w}/chapters/{ch['id']}/revisions")).json()
            assert [x["version"] for x in revs] == [1]
        else:
            assert not full.get("body_plain") and not full.get("body_cipher")


async def test_large_json_is_parsed_inline(admin, monkeypatch):
    monkeypatch.setattr(importer, "SYNC_LIMIT_BYTES", 0)
    w = await mkworld(admin, "导入-大JSON")
    job = (await upload(admin, w, "a.JSON", json.dumps({"entities": [{"type": "人物", "name": "沈砚"}]}).encode())).json()
    assert job["status"] == "done", job
    assert (await admin.get(f"/worlds/{w}/import/{job['id']}")).json()["preview"]["summary"]["new"] == 1


async def test_queued_import_can_be_parsed_on_demand(admin, monkeypatch):
    """cron 没跑时，上传的人可以直接触发解析；重复调用不出错；别人不行；解析失败返回 422。"""
    monkeypatch.setattr(importer, "SYNC_LIMIT_BYTES", 0)
    w = await mkworld(admin, "导入-手动解析")
    md = "# 势力表\n\n| 势力 | 性质 |\n|---|---|\n| 青岚宗 | 正道 |\n".encode()
    job = (await upload(admin, w, "a.md", md)).json()
    assert job["status"] == "queued"
    u = await make_user(admin, "import_other")
    su("INSERT INTO world_member (world_id, user_id, role) VALUES (%s, %s, 'editor')", w, await uid(u))
    assert (await u.post(f"/worlds/{w}/import/{job['id']}/parse")).status_code in (403, 404)
    for _ in range(2):
        r = await admin.post(f"/worlds/{w}/import/{job['id']}/parse")
        assert r.status_code == 200 and r.json()["status"] == "done", r.text
    bad = (await upload(admin, w, "a.zip", b"not a zip")).json()
    assert (await admin.post(f"/worlds/{w}/import/{bad['id']}/parse")).status_code == 422


def test_classify_similar_matches_plain_ratio():
    """批量相似度的结果与逐个比较一致，且不跨类型。"""
    names = ["青岚宗外门弟子甲乙丙丁戊", "青岚宗外门弟子甲乙丙丁己", "赤霄剑"]
    live = [{"id": uuid.uuid4(), "type": t, "name": n, "aliases": [], "version": 1} for t in ("人物", "势力") for n in names]
    out = importer._classify([{"idx": 0, "type": "人物", "name": "青岚宗外门弟子甲乙丙丁庚"}, {"idx": 1, "type": "丹药", "name": "赤霄剑"}], live, set())
    assert out[0]["status"] == "duplicate" and [s["id"] for s in out[0]["similar"]] == [live[0]["id"], live[1]["id"]]
    assert out[1]["status"] == "new" and out[1]["similar"] == []
