"""列表摘要模式与分页：章节、大纲树、设定、伏笔不再整段返回长文本。"""
import uuid

from conftest import make_user

LONG = "很长的章纲。" * 100   # 600 字


async def test_brief_and_paged_lists(admin):
    u = await make_user(admin, f"brief{uuid.uuid4().hex[:6]}")
    w = (await u.post("/worlds", json={"name": "摘要世界", "encrypt_body": False})).json()["id"]
    b = (await u.post(f"/worlds/{w}/books", json={"name": "书"})).json()["id"]
    await u.post(f"/worlds/{w}/outline/volumes", json={"book_id": b, "name": "一"})
    for i in range(7):
        r = await u.post(f"/worlds/{w}/chapters", json={"book_id": b, "volume": 1, "title": f"第{i + 1}章标题", "outline": LONG, "hook": LONG})
        assert r.status_code == 200, r.text

    # 章节：默认仍返回全文字段（老调用不受影响）
    full = (await u.get(f"/worlds/{w}/chapters", params={"book": b})).json()
    assert len(full) == 7 and full[0]["outline"] == LONG

    # 摘要 + 分页
    pg = (await u.get(f"/worlds/{w}/chapters", params={"book": b, "fields": "brief", "paged": 1, "limit": 3, "offset": 3})).json()
    assert pg["total"] == 7 and pg["limit"] == 3 and pg["offset"] == 3
    assert [x["no"] for x in pg["items"]] == [4, 5, 6]
    it = pg["items"][0]
    assert "outline" not in it and "hook" not in it and "body_plain" not in it
    assert len(it["outline_preview"]) == 120 and it["outline_len"] == len(LONG) and it["has_body"] is False

    # 名单模式：只有章号标题
    mn = (await u.get(f"/worlds/{w}/chapters", params={"book": b, "fields": "min"})).json()
    assert len(mn) == 7 and set(mn[0]) == {"id", "book_id", "volume", "no", "title", "word_count", "version", "has_body"}

    # 按标题或章号筛选
    q = (await u.get(f"/worlds/{w}/chapters", params={"book": b, "fields": "brief", "paged": 1, "q": "5"})).json()
    assert q["total"] == 1 and q["items"][0]["no"] == 5

    # 大纲树摘要
    tree = (await u.get(f"/worlds/{w}/outline", params={"book": b, "brief": 1})).json()
    ch = tree[0]["volumes"][0]["chapters"][0]
    assert "outline" not in ch and len(ch["outline_preview"]) == 120 and ch["outline_len"] == len(LONG)
    tree_full = (await u.get(f"/worlds/{w}/outline", params={"book": b})).json()
    assert tree_full[0]["volumes"][0]["chapters"][0]["outline"] == LONG

    # 设定摘要：不带小传
    e = await u.post(f"/worlds/{w}/entities", json={"type": "人物", "name": "甲", "summary": LONG, "profile": {"小传": LONG}})
    assert e.status_code == 200, e.text
    eb = (await u.get(f"/worlds/{w}/entities", params={"fields": "brief"})).json()
    assert "profile" not in eb[0] and "attrs" not in eb[0] and len(eb[0]["summary"]) == 120

    # 伏笔看板摘要
    f = await u.post(f"/worlds/{w}/foreshadows", json={"title": "伏笔", "book_id": b, "description": LONG, "plant_chapter": 1})
    assert f.status_code == 200, f.text
    bd = (await u.get(f"/worlds/{w}/foreshadows/board", params={"book": b, "brief": 1})).json()
    card = (bd["pending"] + bd["overdue"])[0]
    assert "description" not in card and len(card["description_preview"]) == 120
    lst = (await u.get(f"/worlds/{w}/foreshadows", params={"book": b, "brief": 1})).json()
    assert "description" not in lst[0]
