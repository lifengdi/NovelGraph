"""领域数据测试的公共夹具函数（不含用例）。"""
from __future__ import annotations

import itertools

from conftest import make_user

_n = itertools.count(1)


async def setup_world(admin, tag: str, preset: str = "xianxia", encrypt: bool = False):
    """admin 建世界并成为 owner；再建 editor、viewer、stranger 三个用户（editor/viewer 通过邀请加入）。"""
    i = next(_n)
    r = await admin.post("/worlds", json={"name": f"{tag}-{i}", "preset": preset, "encrypt_body": encrypt})
    assert r.status_code == 200, r.text
    w = r.json()["id"]
    ed = await make_user(admin, f"{tag}_ed{i}")
    vw = await make_user(admin, f"{tag}_vw{i}")
    st = await make_user(admin, f"{tag}_st{i}")
    for cl, role in ((ed, "editor"), (vw, "viewer")):
        r = await admin.post(f"/worlds/{w}/invitations", json={"role": role})
        assert r.status_code == 200, r.text
        r = await cl.post(f"/invite/{r.json()['token']}/accept")
        assert r.status_code == 200, r.text
    return {"w": w, "owner": admin, "editor": ed, "viewer": vw, "stranger": st, "p": f"/worlds/{w}"}


def v(row: dict) -> dict:
    return {"If-Match": str(row["version"])}


async def mk_entity(cl, p, name, type_="人物", **kw):
    r = await cl.post(f"{p}/entities", json={"type": type_, "name": name, **kw})
    assert r.status_code == 200, r.text
    return r.json()


async def mk_book(cl, p, name="第一部", **kw):
    r = await cl.post(f"{p}/books", json={"name": name, **kw})
    assert r.status_code == 200, r.text
    return r.json()


async def mk_chapter(cl, p, book_id, **kw):
    r = await cl.post(f"{p}/chapters", json={"book_id": book_id, **kw})
    assert r.status_code == 200, r.text
    return r.json()


async def uid(cl) -> str:
    return (await cl.get("/auth/session")).json()["user"]["id"]
