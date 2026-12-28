"""ws-gateway：Worker WebSocket、LISTEN/NOTIFY 推送、问答 SSE 转发。

starlette TestClient 把整个流式响应缓冲到结束才返回，所以 SSE 请求放在线程里，主线程扮演 Worker（WebSocket）。
TestClient 在自己的事件循环里跑网关；先释放测试进程里共用的数据库连接池，避免连接跨事件循环。
"""
import json
import threading
import time
import uuid

import pytest
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

import gateway.main as gw
from app import db
from aihelp import add_task, make_env, sql, sql1


@pytest.fixture(scope="module")
async def genv(admin):
    env = await make_env(admin, "gw")
    await db.dispose_all()
    return env


@pytest.fixture
def tc(genv, monkeypatch):
    monkeypatch.setattr(gw, "SWEEP_SECONDS", 0.5)
    monkeypatch.setattr(gw, "SSE_IDLE_PING", 0.3)
    with TestClient(gw.app) as c:
        time.sleep(0.6)          # 让 LISTEN 连接就位
        yield c


def hdr(env, role):
    cl = env.clients[role]
    return {"Cookie": f"ng_session={cl.cookies.get('ng_session')}", "X-CSRF-Token": cl.csrf}


def ws_open(tc, env, role):
    return tc.websocket_connect("/worker/ws", headers={"Authorization": f"Bearer {env.dev_tok[role]}"})


def reserve() -> int:
    return sql1("SELECT nextval('ai_task_id_seq')")


def body(env, tid, **kw):
    return {"task_id": tid, "cipher": "Y2lwaGVy", "nonce": "bm9uY2U=", "key_version": 1, "scope": "book",
            "book_id": env.book, "max_chapter": 2, **kw}


def parse_sse(text):
    out = []
    for blk in text.strip().split("\n\n"):
        lines = [x for x in blk.splitlines() if not x.startswith(":")]
        if lines:
            out.append((lines[0].removeprefix("event: "), json.loads(lines[1].removeprefix("data: "))))
    return out


def post_in_thread(tc, url, **kw):
    out = {}

    def run():
        out["r"] = tc.post(url, **kw)
    th = threading.Thread(target=run)
    th.start()
    return th, out


def claim_sql(task_id, device_id, attempt=1):
    sql("UPDATE ai_task SET status = 'running', worker_id = %s, attempts = %s, lease_until = now() + interval '60 seconds' WHERE id = %s",
        device_id, attempt, task_id)


def test_ws_auth(genv, tc):
    with pytest.raises(WebSocketDisconnect) as e:
        with tc.websocket_connect("/worker/ws"):
            pass
    assert e.value.code == 4401
    with pytest.raises(WebSocketDisconnect):
        with tc.websocket_connect("/worker/ws", headers={"Authorization": "Bearer ngd_wrong"}):
            pass


def test_ask_sse_flow_k15_and_fence(genv, tc):
    env = genv
    tid = reserve()
    with ws_open(tc, env, "ed") as ws_ed, ws_open(tc, env, "owner") as ws_owner:
        ws_ed.send_json({"type": "hello", "version": "1.0.0", "busy": False})
        th, out = post_in_thread(tc, f"/api/v1/worlds/{env.w}/ai/ask", json=body(env, tid), headers=hdr(env, "ed"))
        msg = ws_ed.receive_json()
        assert msg == {"type": "task_available", "task_id": tid, "kind": "ask", "priority": 1}
        assert sql("SELECT kind, status, created_by::text, priority, payload->>'scope', payload->>'max_chapter' FROM ai_task WHERE id = %s", tid) == \
            [("ask", "queued", env.users["ed"], 1, "book", "2")]
        claim_sql(tid, env.dev_id["ed"])                                   # 模拟 Worker 经 /tasks/claim 领取
        ws_owner.send_json({"type": "ask_chunk", "task_id": tid, "attempt": 1, "seq": 99, "cipher": "evil", "nonce": "x"})   # 别人的设备：丢弃
        ws_ed.send_json({"type": "ask_chunk", "task_id": tid, "attempt": 2, "seq": 98, "cipher": "old", "nonce": "x"})      # 旧/错 attempt：丢弃
        ws_ed.send_json({"type": "ask_chunk", "task_id": tid, "attempt": 1, "seq": 1, "cipher": "YQ==", "nonce": "bjE="})
        ws_ed.send_json({"type": "ask_chunk", "task_id": tid, "attempt": 1, "seq": 2, "cipher": "Yg==", "nonce": "bjI="})
        ws_ed.send_json({"type": "ask_done", "task_id": tid, "attempt": 1, "sources": [{"kind": "entity", "id": "e1"}]})
        th.join(10)
        r = out["r"]
        assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
        ev = parse_sse(r.text)
        assert [e for e, _ in ev] == ["queued", "chunk", "chunk", "done"], r.text
        assert ev[0][1] == {"task_id": tid} and ev[1][1] == {"seq": 1, "cipher": "YQ==", "nonce": "bjE="}
        assert ev[3][1] == {"sources": [{"kind": "entity", "id": "e1"}]}
        assert "evil" not in r.text and "old" not in r.text
        # K15：问答没有推给 owner 的设备；紧接着的批量任务才是它收到的第一条消息
        other = add_task(env.w, "summarize", env.users["owner"], {"chapter_id": env.ch[0]})
        sql("SELECT pg_notify('ai_task_new', %s)", str(other))
        m = ws_owner.receive_json()
        assert m["task_id"] == other and m["kind"] == "summarize"
    assert gw.S.sse == {}                                                 # 订阅已清理
    sql("UPDATE ai_task SET status = 'cancelled' WHERE world_id = %s", env.w)


def test_ask_error_and_search_result(genv, tc):
    env = genv
    with ws_open(tc, env, "vw") as ws:                                    # viewer 也能问答
        tid = reserve()
        th, out = post_in_thread(tc, f"/api/v1/worlds/{env.w}/ai/ask", json=body(env, tid), headers=hdr(env, "vw"))
        assert ws.receive_json()["task_id"] == tid
        claim_sql(tid, env.dev_id["vw"])
        ws.send_json({"type": "ask_error", "task_id": tid, "attempt": 1, "error": "ollama down"})
        th.join(10)
        assert [e for e, _ in parse_sse(out["r"].text)] == ["queued", "error"]
        assert parse_sse(out["r"].text)[1][1] == {"error": "ollama down"}
        tid = reserve()
        th, out = post_in_thread(tc, f"/api/v1/worlds/{env.w}/ai/search-body", json=body(env, tid), headers=hdr(env, "vw"))
        assert ws.receive_json()["kind"] == "search_body"
        claim_sql(tid, env.dev_id["vw"])
        ws.send_json({"type": "search_result", "task_id": tid, "attempt": 1, "cipher": "cg==", "nonce": "bg=="})
        th.join(10)
        assert parse_sse(out["r"].text)[1] == ("result", {"cipher": "cg==", "nonce": "bg=="})
    sql("UPDATE ai_task SET status = 'cancelled' WHERE world_id = %s", env.w)


def test_no_device_and_timeout(genv, tc, monkeypatch):
    env = genv
    monkeypatch.setattr(gw, "SSE_MAX_SECONDS", 0.8)
    r = tc.post(f"/api/v1/worlds/{env.w}/ai/ask", json=body(env, reserve()), headers=hdr(env, "ed2"))
    assert [e for e, _ in parse_sse(r.text)] == ["queued", "no_device", "error"]
    assert parse_sse(r.text)[2][1] == {"error": "timeout"}
    assert gw.S.sse == {}
    sql("UPDATE ai_task SET status = 'cancelled' WHERE world_id = %s", env.w)


def test_ask_validation(genv, tc, monkeypatch):
    env = genv
    monkeypatch.setattr(gw, "SSE_MAX_SECONDS", 0.01)
    url = f"/api/v1/worlds/{env.w}/ai/ask"
    assert tc.post(url, json=body(env, reserve())).status_code == 401                                  # 没登录
    assert tc.post(url, json=body(env, reserve()), headers={**hdr(env, "ed"), "X-CSRF-Token": "bad"}).status_code == 403
    assert tc.post(f"/api/v1/worlds/{uuid.uuid4()}/ai/ask", json=body(env, reserve()), headers=hdr(env, "ed")).status_code == 404
    assert tc.post(url, json=body(env, reserve(), key_version=5), headers=hdr(env, "ed")).status_code == 409
    assert tc.post(url, json=body(env, reserve() + 1000), headers=hdr(env, "ed")).status_code == 422   # 没有 reserve 过
    tid = reserve()
    assert tc.post(url, json=body(env, tid), headers=hdr(env, "ed")).status_code == 200
    assert tc.post(url, json=body(env, tid), headers=hdr(env, "ed")).status_code == 409                # id 已用
    assert tc.post(url, json=body(env, reserve(), scope="all"), headers=hdr(env, "ed")).status_code == 422
    assert gw.S.sse == {}
    sql("UPDATE ai_task SET status = 'cancelled' WHERE world_id = %s", env.w)


def test_ask_rate_limit(genv, tc, monkeypatch):
    env = genv
    monkeypatch.setattr(gw, "SSE_MAX_SECONDS", 0.01)
    codes = [tc.post(f"/api/v1/worlds/{env.w}/ai/ask", json=body(env, reserve()), headers=hdr(env, "owner")).status_code for _ in range(11)]
    assert codes == [200] * 10 + [429]
    # 正文检索不受问答限流
    assert tc.post(f"/api/v1/worlds/{env.w}/ai/search-body", json=body(env, reserve()), headers=hdr(env, "owner")).status_code == 200
    sql("UPDATE ai_task SET status = 'cancelled' WHERE world_id = %s", env.w)


def test_sweep_revoke_and_key_rotated(genv, tc):
    env = genv
    # 补扫：没有 NOTIFY 的 queued 任务也会被推送（连接时一次，之后每 SWEEP_SECONDS 补扫）
    with ws_open(tc, env, "ed2") as ws:
        tid = add_task(env.w, "classify", env.users["ed2"], {"entity_ids": []}, priority=7)
        m = ws.receive_json()
        assert m["task_id"] == tid and m["kind"] == "classify"
        sql("UPDATE ai_task SET status = 'cancelled' WHERE id = %s", tid)
        # 密钥轮换：只通知世界成员的设备
        sql("SELECT pg_notify('key_rotated', %s)", env.w)
        assert ws.receive_json() == {"type": "key_rotated", "world_id": env.w}
        # 吊销：立即推 revoked 并断开
        sql("UPDATE device_token SET revoked_at = now() WHERE id = %s", env.dev_id["ed2"])
        sql("SELECT pg_notify('device_revoked', %s)", env.dev_id["ed2"])
        assert ws.receive_json() == {"type": "revoked"}
        with pytest.raises(WebSocketDisconnect):
            ws.receive_json()
    with pytest.raises(WebSocketDisconnect):
        with ws_open(tc, env, "ed2"):
            pass
