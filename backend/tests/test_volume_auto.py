"""建卷不填章节范围（自动接在上一卷后面）；建章选卷（自动编号、插入顺延、扩展卷范围）。"""
import uuid

from conftest import make_user


async def test_auto_volume_and_chapter_in_volume(admin):
    u = await make_user(admin, f"vol{uuid.uuid4().hex[:6]}")
    w = (await u.post("/worlds", json={"name": "分卷世界", "encrypt_body": False})).json()["id"]
    b = (await u.post(f"/worlds/{w}/books", json={"name": "书"})).json()["id"]
    v1 = (await u.post(f"/worlds/{w}/outline/volumes", json={"book_id": b, "name": "一"})).json()
    assert v1["chapters"] == [1, None] and v1["seq"] == 1
    for _ in range(3):
        assert (await u.post(f"/worlds/{w}/chapters", json={"book_id": b, "volume": 1, "title": "x"})).status_code == 200
    v2 = (await u.post(f"/worlds/{w}/outline/volumes", json={"book_id": b, "name": "二"})).json()
    assert v2["chapters"] == [4, None]
    vols = {v["seq"]: v for v in (await u.get(f"/worlds/{w}/outline/volumes", params={"book": b})).json()}
    assert vols[1]["chapters"] == [1, 4]
    c4 = (await u.post(f"/worlds/{w}/chapters", json={"book_id": b, "volume": 2, "title": "二卷首"})).json()
    assert c4["no"] == 4
    # 往第一卷再加一章：插在第 4 章位置，后面顺延，卷范围跟着动
    c = (await u.post(f"/worlds/{w}/chapters", json={"book_id": b, "volume": 1, "title": "补一章"})).json()
    assert c["no"] == 4
    vols = {v["seq"]: v for v in (await u.get(f"/worlds/{w}/outline/volumes", params={"book": b})).json()}
    assert vols[1]["chapters"] == [1, 5] and vols[2]["chapters"] == [5, None]
    nos = {x["title"]: x["no"] for x in (await u.get(f"/worlds/{w}/chapters", params={"book": b})).json()}
    assert nos["二卷首"] == 5
