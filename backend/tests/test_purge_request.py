from test_dom_common import setup_world


async def test_purge_request_list_notify_cancel(admin):
    s = await setup_world(admin, "purge")
    w, p, ow, ed, vw = s["w"], s["p"], s["owner"], s["editor"], s["viewer"]
    assert (await ow.put(f"{p}/members/{(await ed.get('/auth/session')).json()['user']['id']}", json={"role": "owner"})).status_code == 200
    assert (await ed.get(f"{p}/purge")).status_code == 200      # 现在是所有者
    assert (await vw.get(f"{p}/purge")).status_code == 403
    assert (await ow.get(f"{p}/purge")).json() == []
    r = await ow.post(f"{p}/purge")
    assert r.status_code == 200, r.text
    jid = r.json()["job_id"]
    assert (await ow.post(f"{p}/purge")).status_code == 409          # 不重复申请
    lst = (await ed.get(f"{p}/purge")).json()
    assert [x["job_id"] for x in lst] == [jid] and lst[0]["runs_after"] > lst[0]["created_at"]
    assert (await ow.get(p)).json()["archived_at"]
    notes = (await ed.get("/notifications")).json()
    items = notes["items"] if isinstance(notes, dict) else notes
    assert any(n["kind"] == "purge_requested" for n in items)
    assert (await ed.post(f"{p}/purge/{jid}/cancel")).status_code == 200     # 另一位所有者也能取消
    assert (await ow.get(f"{p}/purge")).json() == []
    assert (await ow.get(p)).json()["archived_at"] is None                   # 申请前没归档：取消后恢复
    assert (await ow.post(f"{p}/purge/{jid}/cancel")).status_code == 404
