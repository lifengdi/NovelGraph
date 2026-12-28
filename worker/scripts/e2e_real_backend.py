#!/usr/bin/env python
"""Worker ⇄ 真实后端端到端联调（可重复运行）。

用法（在 worker/ 下，开发库容器 ng-dev 已启动）：

    .venv/bin/python scripts/e2e_real_backend.py            # 自动起 App(8060) 与网关(8061)，跑完保留它们的日志
    .venv/bin/python scripts/e2e_real_backend.py --no-spawn # App/网关已经在跑（用同一个开发库）

做了什么
--------
1. 用管理员（默认 adminadmin / admin-password-1，可用 E2E_ADMIN_USER / E2E_ADMIN_PASSWORD 覆盖）建一个一次性测试用户
   `e2e<时间戳>`，用 worker 的 crypto.py 生成密钥对、世界 DEK、包裹签名，建两个加密世界（A 跑任务，B 只测密钥轮换）。
2. 起一个小反向代理（模拟 Caddy：/worker/ws 与 /ai/ask、/ai/search-body 去网关，其余去 App）和一个假 Ollama
   （默认 127.0.0.1:11500，不碰真 Ollama 的 11434）。
3. 用真实的 `python -m novelgraph_worker login` + `run`（子进程，钥匙串换成临时文件，Worker 数据目录是临时目录）连上去，依次验证：
   sync_chapter（review / auto）、extract_entities、summarize 自动写入 chapter.summary_cipher 并解密、embed_entities（再用
   /worker/.../retrieve 语义召回验证向量确实写进去了）、classify/dedup/ooc_check、embed_body + search_body、ask（SSE 读取并解密）、
   export_full（markdown/docx/epub 三种）、世界 AI 设置生效（关闭的任务类型不领取）、密钥轮换后 Worker 取到新版本 DEK、设备吊销后立即断开。
4. 最后打印 PASS/FAIL 汇总，有失败时退出码为 1。

测试数据（用户 e2e*、两个世界）会留在开发库里，不清理；每次运行用新的用户名，互不影响。
依赖：worker 的 test 额外依赖（starlette、uvicorn）。不运行 git，不碰 Docker。
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

import httpx
import uvicorn
import websockets
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, StreamingResponse
from starlette.routing import Route, WebSocketRoute
from starlette.websockets import WebSocket, WebSocketDisconnect

WORKER_DIR = Path(__file__).resolve().parent.parent
ROOT = WORKER_DIR.parent
BACKEND = ROOT / "backend"
sys.path.insert(0, str(WORKER_DIR))

from novelgraph_worker import crypto as C  # noqa: E402
from novelgraph_worker.pipelines.embed import entity_text  # noqa: E402

APP_PORT, GW_PORT = int(os.environ.get("E2E_APP_PORT", 8060)), int(os.environ.get("E2E_GW_PORT", 8061))
PROXY_PORT, OLLAMA_PORT = int(os.environ.get("E2E_PROXY_PORT", 8062)), int(os.environ.get("E2E_OLLAMA_PORT", 11500))
APP, GW = f"http://127.0.0.1:{APP_PORT}", f"http://127.0.0.1:{GW_PORT}"
PROXY = f"http://127.0.0.1:{PROXY_PORT}"
ADMIN = (os.environ.get("E2E_ADMIN_USER", "adminadmin"), os.environ.get("E2E_ADMIN_PASSWORD", "admin-password-1"))
PASSPHRASE = "e2e passphrase 123456"

RESULTS: list[tuple[bool, str]] = []


def check(cond: bool, msg: str, detail: object = "") -> bool:
    RESULTS.append((bool(cond), msg))
    print(f"  [{'PASS' if cond else 'FAIL'}] {msg}" + (f"  -> {detail}" if (detail != "" and not cond) else ""), flush=True)
    return bool(cond)


def step(title: str) -> None:
    print(f"\n== {title}", flush=True)


# ---------------------------------------------------------------- 假 Ollama
def fake_vec(text: str) -> list[float]:
    h = hashlib.sha256(text.encode()).digest()
    return [((h[i % 32] / 255.0) - 0.5) + (0.001 * (i % 7)) for i in range(1024)]


class MockOllama:
    """按请求里 format（JSON Schema）的字段决定返回什么；问答流式回答由 self.answer 指定。"""

    def __init__(self) -> None:
        self.answer: list[str] = ["（未设置）"]
        self.requests: list[dict] = []

    def chat_json(self, body: dict) -> str:
        props = set(((body.get("format") or {}).get("properties") or {}))
        user = body["messages"][-1]["content"]
        if "changes" in props:
            if "炼气七层" in user:                                    # 第 2 章（auto 模式）
                return json.dumps({"changes": [
                    {"type": "set_state", "entity": "沈砚", "attrs": {"境界": "炼气七层"}, "para": 0, "confidence": 0.95},
                    {"type": "new_entity", "entity": "青云宗", "entity_type": "势力", "summary": "沈砚所在的宗门", "para": 0, "confidence": 0.9}]})
            return json.dumps({"changes": [                            # 第 1 章（review 模式）
                {"type": "set_state", "entity": "沈砚", "attrs": {"境界": "炼气六层"}, "para": 1, "confidence": 0.9},
                {"type": "new_relation", "src": "葛长老", "dst": "沈砚", "relation_type": "师徒", "para": 1, "confidence": 0.9},
                {"type": "new_event", "title": "拜师", "participants": [{"name": "沈砚", "role": "徒"}, {"name": "葛长老", "role": "师"}],
                 "place": "落枫坊市", "para": 1, "confidence": 0.85},
                {"type": "new_entity", "entity": "老钱", "entity_type": "人物", "summary": "药铺掌柜", "para": 2, "confidence": 0.8}]})
        if "summary" in props:
            return json.dumps({"summary": "沈砚在青云宗突破到炼气七层。" if "炼气七层" in user else "沈砚拜葛长老为师，突破到炼气六层。"})
        if "entities" in props:
            return json.dumps({"entities": [{"name": "老钱", "type": "人物", "summary": "药铺掌柜", "confidence": 0.9},
                                            {"name": "沈砚", "type": "人物", "confidence": 0.9}], "relations": []})
        if "items" in props:
            return json.dumps({"items": [{"name": "葛长老", "type": "人物", "tags": ["长老"], "faction": "青云宗", "confidence": 0.8}]})
        if "issues" in props:
            return json.dumps({"issues": [{"description": "沈砚言行与设定不符", "subjects": ["沈砚"], "confidence": 0.7}]})
        if "same" in props:
            return json.dumps({"same": True, "confidence": 0.9})
        return "{}"

    def app(self) -> Starlette:
        async def chat(r: Request):
            body = await r.json()
            self.requests.append(body)
            if body.get("stream"):
                lines = [json.dumps({"message": {"content": p}, "done": False}) for p in self.answer]
                lines.append(json.dumps({"message": {"content": ""}, "done": True}))
                return StreamingResponse(iter([("\n".join(lines) + "\n").encode()]), media_type="application/x-ndjson")
            return JSONResponse({"message": {"content": self.chat_json(body)}, "done": True})

        async def embed(r: Request):
            body = await r.json()
            return JSONResponse({"embeddings": [fake_vec(t) for t in body["input"]]})
        return Starlette(routes=[Route("/api/chat", chat, methods=["POST"]), Route("/api/embed", embed, methods=["POST"])])


# ---------------------------------------------------------------- 反向代理（模拟 Caddy）
def make_proxy() -> Starlette:
    gw_paths = re.compile(r"^/api/v1/worlds/[^/]+/ai/(ask|search-body)$")
    skip = {"host", "content-length", "transfer-encoding", "connection", "content-encoding"}
    http = httpx.AsyncClient(timeout=None)

    async def forward(request: Request):
        path = request.url.path
        url = (GW if gw_paths.match(path) else APP) + path + (("?" + request.url.query) if request.url.query else "")
        req = http.build_request(request.method, url, content=await request.body(),
                                 headers=[(k, v) for k, v in request.headers.items() if k.lower() not in skip])
        up = await http.send(req, stream=True)

        async def body():
            try:
                async for chunk in up.aiter_raw():
                    yield chunk
            finally:
                await up.aclose()
        resp = StreamingResponse(body(), status_code=up.status_code)
        resp.raw_headers = [(k.lower().encode(), v.encode()) for k, v in up.headers.multi_items() if k.lower() not in skip]
        return resp

    async def ws_proxy(ws: WebSocket):
        try:
            up = await websockets.connect(f"ws://127.0.0.1:{GW_PORT}/worker/ws", ping_interval=None,
                                          additional_headers={"Authorization": ws.headers.get("authorization", "")})
        except Exception:  # noqa: BLE001  网关拒绝（令牌无效/已吊销）
            await ws.close(4401)
            return
        await ws.accept()

        async def c2u():
            try:
                while True:
                    await up.send(await ws.receive_text())
            except (WebSocketDisconnect, RuntimeError):
                pass

        async def u2c():
            try:
                async for m in up:
                    await ws.send_text(m if isinstance(m, str) else m.decode())
            except Exception:  # noqa: BLE001
                pass
        t = [asyncio.create_task(c2u()), asyncio.create_task(u2c())]
        await asyncio.wait(t, return_when=asyncio.FIRST_COMPLETED)
        for x in t:
            x.cancel()
        await up.close()
        try:
            await ws.close(up.close_code or 1000)
        except Exception:  # noqa: BLE001
            pass
    return Starlette(routes=[WebSocketRoute("/worker/ws", ws_proxy),
                             Route("/{p:path}", forward, methods=["GET", "POST", "PUT", "DELETE", "PATCH"])])


class Serve:
    def __init__(self, app: Starlette, port: int):
        self.server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error", ws="websockets-sansio"))

    async def __aenter__(self):
        self.task = asyncio.create_task(self.server.serve())
        for _ in range(200):
            if self.server.started:
                return self
            await asyncio.sleep(0.05)
        raise RuntimeError("server did not start")

    async def __aexit__(self, *a):
        self.server.should_exit = True
        await self.task


# ---------------------------------------------------------------- App 客户端（会话 cookie + CSRF）
class Api(httpx.AsyncClient):
    csrf = ""

    async def request(self, method, url, **kw):  # type: ignore[override]
        h = dict(kw.pop("headers", None) or {})
        if self.csrf:
            h.setdefault("X-CSRF-Token", self.csrf)
        r = await super().request(method, url, headers=h, **kw)
        try:
            j = r.json()
            if isinstance(j, dict) and j.get("csrf"):
                self.csrf = j["csrf"]
        except Exception:  # noqa: BLE001
            pass
        return r

    async def ok(self, method: str, url: str, **kw):
        r = await self.request(method, url, **kw)
        if r.status_code >= 400:
            raise RuntimeError(f"{method} {url} -> {r.status_code} {r.text[:300]}")
        return r.json() if r.content else None


async def wait_http(url: str, timeout: float = 30) -> bool:
    end = time.monotonic() + timeout
    async with httpx.AsyncClient() as c:
        while time.monotonic() < end:
            try:
                if (await c.get(url)).status_code == 200:
                    return True
            except httpx.HTTPError:
                pass
            await asyncio.sleep(0.3)
    return False


# ---------------------------------------------------------------- 加密世界夹具
class Identity:
    def __init__(self, user_id: str):
        self.user_id = user_id
        self.ecdh, self.sign = C.ec.generate_private_key(C.ec.SECP256R1()), C.ec.generate_private_key(C.ec.SECP256R1())
        self.ecdh_pub, self.sign_pub = C.raw_public(self.ecdh.public_key()), C.raw_public(self.sign.public_key())
        self.fp = C.fingerprint(self.ecdh_pub, self.sign_pub)

    def keypair_body(self) -> dict:
        keys = C.PrivateKeys(C.private_pkcs8(self.ecdh), C.private_pkcs8(self.sign))
        params = {"alg": "argon2id", "m": 65536, "t": 3, "p": 1}
        salt, rsalt = os.urandom(16), os.urandom(16)
        pc, pn = C.encrypt_private_keys(C.derive_key(PASSPHRASE, salt, params), keys, self.user_id, 1)
        rc, rn = C.encrypt_private_keys(C.derive_key("recovery-secret-not-used", rsalt, params), keys, self.user_id, 1, recovery=True)
        b = C.b64e
        return {"ecdh_pub": b(self.ecdh_pub), "sign_pub": b(self.sign_pub), "private_cipher": b(pc), "private_nonce": b(pn),
                "kdf_salt": b(salt), "kdf_params": params, "recovery_cipher": b(rc), "recovery_nonce": b(rn),
                "recovery_salt": b(rsalt), "recovery_kdf": params}

    def wrap_body(self, world_id: str, dek: bytes, version: int) -> dict:
        w = C.wrap_dek(dek, world_id, self.user_id, version, 1, self.ecdh_pub, self.sign)
        return {"user_id": self.user_id, "key_version": version, "recipient_key_no": 1, "ephemeral_pub": C.b64e(w["ephemeral_pub"]),
                "wrapped_dek": C.b64e(w["wrapped_dek"]), "wrapper_key_no": 1, "wrapper_fingerprint": self.fp,
                "signature": C.b64e(w["signature"])}


class World:
    def __init__(self, wid: str, dek: bytes):
        self.id, self.dek, self.kv = wid, dek, 1
        self.book = ""
        self.ent: dict[str, str] = {}
        self.ch: dict[int, str] = {}


# ---------------------------------------------------------------- 主流程
class E2E:
    def __init__(self, a: argparse.Namespace):
        self.a = a
        self.tmp = Path(tempfile.mkdtemp(prefix="ng-e2e-"))
        self.procs: list[subprocess.Popen] = []
        self.ollama = MockOllama()
        self.user = Api(base_url=PROXY + "/api/v1", timeout=60)
        self.dev_token = ""
        self.dev_id = ""
        self.worker: subprocess.Popen | None = None

    # ---- 进程
    def spawn_backend(self) -> None:
        uv = BACKEND / ".venv" / "bin" / "uvicorn"
        for name, mod, port in (("app", "app.main:app", APP_PORT), ("gateway", "gateway.main:app", GW_PORT)):
            log = open(self.tmp / f"{name}.log", "wb")
            self.procs.append(subprocess.Popen([str(uv), mod, "--port", str(port), "--workers", "1"], cwd=BACKEND, stdout=log, stderr=log))

    def env(self) -> dict:
        e = dict(os.environ, NOVELGRAPH_WORKER_HOME=str(self.tmp / "home"), NOVELGRAPH_WORKER_KEYSTORE_FILE=str(self.tmp / "keystore.json"),
                 PYTHONUNBUFFERED="1")
        return e

    async def cli(self, *args: str, stdin: str | None = None, timeout: float = 60) -> subprocess.CompletedProcess:
        """在线程里跑：代理和假 Ollama 与脚本同在一个事件循环，阻塞会死锁。"""
        return await asyncio.to_thread(subprocess.run,[sys.executable, "-m", "novelgraph_worker", *args], input=stdin, capture_output=True, text=True,
                                     env=self.env(), timeout=timeout, cwd=WORKER_DIR, start_new_session=True)   # 无控制终端：getpass 退回读 stdin

    def start_worker(self) -> None:
        log = open(self.tmp / "worker.log", "ab")
        self.worker = subprocess.Popen([sys.executable, "-m", "novelgraph_worker", "run"], env=self.env(), cwd=WORKER_DIR, stdout=log, stderr=log,
                                       start_new_session=True)

    def worker_log(self) -> str:
        p = self.tmp / "worker.log"
        return p.read_text("utf-8", "replace") if p.exists() else ""

    # ---- 建数据
    async def setup(self) -> None:
        step("准备：管理员建用户、密钥对、两个加密世界")
        admin = Api(base_url=APP + "/api/v1", timeout=60)
        await admin.ok("POST", "/auth/login", json={"username": ADMIN[0], "password": ADMIN[1]})
        self.username = f"e2e{int(time.time())}"
        pw = f"{self.username}-password-1"
        await admin.ok("POST", "/admin/users", json={"username": self.username, "password": pw})
        await self.user.ok("POST", "/auth/login", json={"username": self.username, "password": pw})
        sess = await self.user.ok("GET", "/auth/session")
        uid = (sess.get("user") or sess).get("id") or sess["user_id"]
        self.me = Identity(uid)
        await self.user.ok("POST", "/me/keypair", json=self.me.keypair_body())
        check(True, f"用户 {self.username} ({uid}) 与密钥对已建立")
        self.A, self.B = await self.make_world("e2e-A"), await self.make_world("e2e-B(轮换)")
        A = self.A
        await self.user.ok("PUT", f"/worlds/{A.id}/settings", json={
            "sync": {"mode": "review", "threshold": 0.8, "scope": ["state", "relation", "map", "event", "entity"]},
            "ai": {"extract_threshold": 0.6, "max_entities": 300, "pause_on_pressure": False, "ask_scope": "world", "qa_top_k": 20,
                   "qa_cite": True, "qa_no_answer": "设定中没有", "prompts": {}, "tasks": {}}})
        A.book = (await self.user.ok("POST", f"/worlds/{A.id}/books", json={"name": "第一卷"}))["id"]
        for name, typ in (("沈砚", "人物"), ("葛长老", "人物"), ("落枫坊市", "地点")):
            A.ent[name] = (await self.user.ok("POST", f"/worlds/{A.id}/entities", json={"type": typ, "name": name, "summary": f"{name}的设定"}))["id"]
        texts = {1: "沈砚在落枫坊市遇见了葛长老。\n\n葛长老收他为徒，沈砚突破到炼气六层。\n\n夜里，沈砚离开了落枫坊市，路上结识了药铺掌柜老钱。",
                 2: "沈砚在青云宗修炼，境界突破到炼气七层。"}
        for no, t in texts.items():
            A.ch[no] = (await self.user.ok("POST", f"/worlds/{A.id}/chapters", json={"book_id": A.book, "no": no, "title": f"第{no}章"}))["id"]
            await self.save_body(A, no, t)
        self.texts = texts
        d = await self.user.ok("POST", "/me/devices", json={"name": "e2e-worker"})
        self.dev_token, self.dev_id = d["token"], d["id"]
        check(True, "两个世界、3 个设定、2 个章节密文、设备令牌已建好")

    async def make_world(self, name: str) -> World:
        w = (await self.user.ok("POST", "/worlds", json={"name": name, "encrypt_body": True}))["id"]
        world = World(w, os.urandom(32))
        await self.user.ok("POST", f"/worlds/{w}/keys", json=self.me.wrap_body(w, world.dek, 1))
        return world

    async def save_body(self, w: World, no: int, text: str) -> None:
        cid = w.ch[no]
        cur = await self.user.ok("GET", f"/worlds/{w.id}/chapters/{cid}")
        rev = cur["body_rev"] + 1
        enc = C.encrypt_text(w.dek, text, C.aad_chapter_body(cid, w.book, w.kv, rev))
        await self.user.ok("PUT", f"/worlds/{w.id}/chapters/{cid}/body", headers={"If-Match": str(cur["version"])}, json={
            "body_cipher": enc["cipher"], "body_nonce": enc["nonce"], "key_version": w.kv, "body_rev": rev,
            "body_hash": C.body_hash(w.dek, text), "word_count": len(text)})

    # ---- 任务
    async def submit(self, kind: str, payload: dict) -> int:
        return (await self.user.ok("POST", f"/worlds/{self.A.id}/ai/tasks", json={"kind": kind, "payload": payload}))["id"]

    async def wait_tasks(self, ids: list[int], timeout: float = 90) -> dict[int, dict]:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            rows = {t["id"]: t for t in await self.user.ok("GET", f"/worlds/{self.A.id}/ai/tasks", params={"limit": 200})}
            if all(rows.get(i, {}).get("status") in ("done", "failed", "dead", "cancelled") for i in ids):
                return {i: rows[i] for i in ids}
            await asyncio.sleep(0.5)
        raise TimeoutError(f"tasks {ids} not finished: {self.worker_log()[-800:]}")

    async def run_tasks(self, specs: list[tuple[str, dict]], label: str) -> list[int]:
        ids = [await self.submit(k, p) for k, p in specs]
        res = await self.wait_tasks(ids)
        for (k, _), i in zip(specs, ids):
            check(res[i]["status"] == "done", f"{label}: {k} 任务 #{i} 完成", res[i].get("error"))
        return ids

    async def suggestions(self, task: int, status: str | None = "pending") -> list[dict]:
        """status=None：不分状态（pending + accepted + rejected + stale）。"""
        out: list[dict] = []
        for st in ([status] if status else ["pending", "accepted", "rejected", "stale"]):
            out += await self.user.ok("GET", f"/worlds/{self.A.id}/ai/suggestions", params={"task": task, "status": st, "limit": 200})
        return out

    # ---- 场景
    async def login_and_run(self) -> None:
        step("Worker：login + run（真实子进程）")
        (self.tmp / "home").mkdir()
        (self.tmp / "home" / "config.toml").write_text(
            f'ollama_url = "http://127.0.0.1:{OLLAMA_PORT}"\nexport_dir = "{self.tmp / "exports"}"\ndb_path = "{self.tmp / "vectors.sqlite3"}"\n', "utf-8")
        r = await self.cli("login", PROXY, stdin=f"{self.dev_token}\n{PASSPHRASE}\n")
        print("   " + r.stdout.strip().replace("\n", "\n   "))
        check(r.returncode == 0 and "登录成功" in r.stdout, "novelgraph-worker login 成功（解私钥、验包裹签名、取 DEK）", r.stderr[-300:])
        check(self.A.id in r.stdout or C.norm_uuid(self.A.id) in r.stdout, "login 输出里有世界 A 的 DEK 版本")
        self.start_worker()
        end = time.monotonic() + 30
        async with httpx.AsyncClient() as c:
            while time.monotonic() < end:
                if (await c.get(GW + "/api/health")).json().get("devices") == 1:
                    break
                await asyncio.sleep(0.3)
        check((await httpx.AsyncClient().get(GW + "/api/health")).json().get("devices") == 1, "Worker 已通过代理连上网关 WebSocket（devices=1）")

    async def scenario_sync_review(self) -> None:
        step("sync_chapter · review 模式")
        A = self.A
        r = await self.user.ok("POST", f"/worlds/{A.id}/chapters/{A.ch[1]}/sync", json={"changed_paras": [0, 1, 2]})
        tid = r["task_id"]
        res = await self.wait_tasks([tid])
        check(res[tid]["status"] == "done", f"sync_chapter 任务 #{tid} 完成（payload 字段 paras）", res[tid].get("error"))
        sug = await self.suggestions(tid)
        kinds = sorted(s["kind"] for s in sug)
        print("   待审核建议:", kinds)
        check({"set_state", "new_relation", "new_event", "new_entity"} <= set(kinds), "review 模式：建议全部是 pending（set_state/new_relation/new_event/new_entity）")
        st = next(s for s in sug if s["kind"] == "set_state")
        check(st["base_versions"].get(f"entity:{A.ent['沈砚']}") is not None, "set_state 带 base_versions（实体 version 来自 /context）", st["base_versions"])
        acc = [s["id"] for s in sug if s["kind"] in ("set_state", "new_relation")]
        out = await self.user.ok("POST", f"/worlds/{A.id}/ai/suggestions/accept", json={"ids": acc, "chapter_id": A.ch[1]})
        check(all(x.get("ok") for x in out["results"]), "人工采纳 set_state + new_relation 成功（版本核对通过）", out)

    async def scenario_sync_auto(self) -> None:
        step("sync_chapter · auto 模式 + summarize 自动写入")
        A = self.A
        await self.user.ok("PUT", f"/worlds/{A.id}/settings", json={"sync": {"mode": "auto", "threshold": 0.8,
                                                                            "scope": ["state", "relation", "map", "event", "entity"]}})
        tid = (await self.user.ok("POST", f"/worlds/{A.id}/chapters/{A.ch[2]}/sync", json={"changed_paras": [0]}))["task_id"]
        res = await self.wait_tasks([tid])
        check(res[tid]["status"] == "done", f"sync_chapter(auto) 任务 #{tid} 完成", res[tid].get("error"))
        acc = await self.suggestions(tid, "accepted")
        print("   自动写入:", sorted(s["kind"] for s in acc))
        check({"set_state", "new_entity"} <= {s["kind"] for s in acc}, "auto 模式：set_state、new_entity 直接写入（status=accepted）")
        batches = await self.user.ok("GET", f"/worlds/{A.id}/sync-batches", params={"chapter": A.ch[2]})
        check(bool(batches) and batches[0]["mode"] == "auto" and batches[0]["n_changes"] >= 2, "产生 auto 批次（可整批撤销）", batches[:1])
        ents = await self.user.ok("GET", f"/worlds/{A.id}/entities", params={"q": "青云宗"})
        items = ents.get("items", ents) if isinstance(ents, dict) else ents
        check(any(e["name"] == "青云宗" for e in items), "新实体「青云宗」已由服务端自动写库")
        (sid,) = await self.run_tasks([("summarize", {"chapter_id": A.ch[2]})], "summarize(auto)")
        ch = await self.user.ok("GET", f"/worlds/{A.id}/chapters/{A.ch[2]}")
        blob = C.b64d(ch["summary_cipher"]) if ch.get("summary_cipher") else b""
        text = C.gcm_decrypt(A.dek, blob[12:], blob[:12], C.aad_chapter_summary(A.ch[2], A.kv)).decode() if blob else ""
        print("   chapter.summary_cipher 解密:", text)
        check(text == "沈砚在青云宗突破到炼气七层。", "summarize：auto 模式下摘要直接写入 chapter.summary_cipher 且可解密")

    async def scenario_batch_tasks(self) -> None:
        step("extract / embed_entities / classify / dedup / ooc_check")
        A = self.A
        dup = (await self.user.ok("POST", f"/worlds/{A.id}/entities", json={"type": "人物", "name": "葛长老A"}))["id"]
        ids = await self.run_tasks([
            ("extract_entities", {"chapter_id": A.ch[1]}), ("extract_relations", {"chapter_id": A.ch[1]}),
            ("embed_entities", {"entity_ids": list(A.ent.values())}), ("classify", {"entity_ids": [A.ent["葛长老"]]}),
            ("dedup", {"entity_ids": [A.ent["葛长老"], dup]}), ("ooc_check", {"chapter_id": A.ch[1], "entity_ids": [A.ent["沈砚"]]}),
            ("embed_body", {"chapter_id": A.ch[1]}), ("embed_body", {"chapter_id": A.ch[2]})], "批量")
        by = {k: await self.suggestions(i, None) for k, i in zip(("extract", "rel", "emb", "classify", "dedup", "ooc"), ids[:6])}
        check(any(s["kind"] == "new_entity" and s["target"]["name"] == "老钱" for s in by["extract"]), "extract_entities：建议新实体「老钱」（沈砚已存在，被名字对齐过滤）")
        check(any(s["kind"] == "set_attr" for s in by["classify"]), "classify：set_attr 建议（用 GET /entities?ids= 取详情）")
        check(any(s["kind"] == "merge" for s in by["dedup"]), "dedup：merge 建议（葛长老 / 葛长老A）")
        w = [s for s in by["ooc"] if s["kind"] == "warning"]
        check(bool(w), "ooc_check：warning 建议")
        if w:
            t = w[0]["target"]
            pt = C.decrypt_text(A.dek, t["cipher"], t["nonce"], C.aad_suggestion(w[0]["task_id"], w[0]["attempt"], w[0]["seq"], t["key_version"]))
            check(pt == "沈砚言行与设定不符", "warning 说明密文可用世界 DEK 解密", pt)
        # 向量确实写进云端：用 GET /worker/.../entities 取详情，算同样的文本向量去语义召回
        async with httpx.AsyncClient(base_url=PROXY + "/api/v1/worker", headers={"Authorization": f"Bearer {self.dev_token}"}) as dev:
            det = (await dev.get(f"/worlds/{A.id}/entities", params={"ids": A.ent["沈砚"]})).json()["items"][0]
            check({"summary", "attrs", "aliases", "type", "version"} <= set(det), "GET /worker/worlds/{w}/entities?ids= 返回 summary/attrs/aliases/type/version", sorted(det))
            rr = (await dev.post(f"/worlds/{A.id}/retrieve", json={"terms": [], "embedding": fake_vec(entity_text(det)), "k": 5})).json()
            top = rr["entities"][0] if rr["entities"] else {}
            check(top.get("id") == A.ent["沈砚"] and "sem" in top.get("sources", []), "embed_entities：向量已写入 entity_embedding（语义召回命中沈砚）", rr["entities"][:1])

    async def scenario_disabled_kind(self) -> None:
        step("世界 AI 设置：关闭的任务类型不领取")
        A = self.A
        s = await self.user.ok("GET", f"/worlds/{A.id}/settings")
        ai = {**s["ai"], "tasks": {"soft_conflict": {"on": False, "auto": False, "pri": 8}}}
        await self.user.ok("PUT", f"/worlds/{A.id}/settings", json={"ai": ai})
        await asyncio.sleep(13)             # Worker 领任务前最多每 10 秒刷新一次设置
        tid = await self.submit("soft_conflict", {"chapter_id": A.ch[1]})
        await asyncio.sleep(12)
        rows = {t["id"]: t for t in await self.user.ok("GET", f"/worlds/{A.id}/ai/tasks", params={"limit": 200})}
        st = rows[tid]["status"]
        check(st == "queued", "soft_conflict 在 AI 设置里关闭后一直 queued（Worker 不领取）", st)
        await self.user.ok("PUT", f"/worlds/{A.id}/settings", json={"ai": {**ai, "tasks": {}}})
        res = await self.wait_tasks([tid], 60)
        check(res[tid]["status"] == "done", "重新开启后任务被领取并完成", res[tid])

    async def scenario_ask_search(self) -> None:
        step("ask（SSE 流式 + 解密）、search_body")
        A = self.A
        gid = A.ent["葛长老"]
        self.ollama.answer = ["葛长老是沈砚的师父 [", gid, "]，", "沈砚见 [", A.ent["沈砚"], "]。"]
        tid = (await self.user.ok("POST", f"/worlds/{A.id}/ai/tasks/reserve"))["task_id"]
        q = {"question": "葛长老和沈砚是什么关系？", "scope": "world"}
        enc = C.encrypt_text(A.dek, json.dumps(q, ensure_ascii=False), C.aad_task(tid, 0, A.kv))
        events = await self.sse(f"/worlds/{A.id}/ai/ask", {"task_id": tid, **enc, "key_version": A.kv, "scope": "world"})
        names = [e for e, _ in events]
        print("   SSE 事件:", names)
        chunks = sorted((d for e, d in events if e == "chunk"), key=lambda d: d["seq"])
        text = "".join(C.decrypt_text(A.dek, d["cipher"], d["nonce"], C.aad_task(tid, d["seq"], A.kv)) for d in chunks)
        print("   解密后的回答:", text)
        done = next((d for e, d in events if e == "done"), None)
        check(names[0] == "queued" and "no_device" not in names and bool(chunks) and done is not None, "SSE：queued → chunk… → done，设备在线")
        check(text == "".join(self.ollama.answer), "回答块用 task|id|seq|kv 的 AAD 逐块解密，拼接一致")
        srcs = {s["id"] for s in (done or {}).get("sources", [])}
        check({gid, A.ent["沈砚"]} <= srcs, "done.sources 含被引用的实体 id", srcs)
        prompt = self.ollama.requests[-1]["messages"][1]["content"]
        check("师徒" in prompt, "召回上下文含一跳邻居关系「葛长老 —师徒→ 沈砚」（neighbors 契约对齐）", prompt[:300])
        # search_body
        tid = (await self.user.ok("POST", f"/worlds/{A.id}/ai/tasks/reserve"))["task_id"]
        enc = C.encrypt_text(A.dek, json.dumps({"question": "拜师", "scope": "world"}, ensure_ascii=False), C.aad_task(tid, 0, A.kv))
        events = await self.sse(f"/worlds/{A.id}/ai/search-body", {"task_id": tid, **enc, "key_version": A.kv, "scope": "world"})
        res = next((d for e, d in events if e == "result"), None)
        hits = json.loads(C.decrypt_text(A.dek, res["cipher"], res["nonce"], C.aad_task(tid, 1, A.kv))) if res else []
        print("   search_body 结果:", hits[:3])
        check(bool(hits) and {h["chapter_id"] for h in hits} <= set(A.ch.values()), "search_body：本地向量检索结果密文可解密，章节 id 合法")

    async def sse(self, path: str, body: dict) -> list[tuple[str, dict]]:
        out: list[tuple[str, dict]] = []
        async with self.user.stream("POST", path, json=body, headers={"X-CSRF-Token": self.user.csrf}, timeout=90) as r:
            if r.status_code != 200:
                raise RuntimeError(f"{path} -> {r.status_code} {(await r.aread())[:200]!r}")
            ev = None
            async for line in r.aiter_lines():
                if line.startswith("event:"):
                    ev = line[6:].strip()
                elif line.startswith("data:") and ev:
                    out.append((ev, json.loads(line[5:])))
                    if ev in ("done", "error", "result"):
                        break
        return out

    async def scenario_export(self) -> None:
        step("export_full：markdown / docx / epub")
        A = self.A
        await self.run_tasks([("export_full", {"format": f, "book_id": A.book, "title": f"e2e-{f}"}) for f in ("markdown", "docx", "epub")], "导出")
        ex = self.tmp / "exports"
        listing = sorted(p.name for p in ex.iterdir()) if ex.exists() else []
        print("   导出目录:", listing)
        md = next((p for p in ex.glob("e2e-markdown-*") if p.is_dir()), None)
        chapters = sorted((md / "chapters").glob("*.md")) if md else []
        check(len(chapters) == 2 and "葛长老收他为徒" in chapters[0].read_text("utf-8"), "markdown：文件夹含设定包与 2 个章节正文（本地解密）")
        check(any(ex.glob("e2e-docx-*.docx")), "docx 已写出")
        check(any(ex.glob("e2e-epub-*.epub")), "epub 已写出")

    async def scenario_rotation(self) -> None:
        step("密钥轮换 → key_rotated → Worker 取到新版本 DEK")
        B = self.B
        before = (await self.cli("status")).stdout
        check(f"world {C.norm_uuid(B.id)}: DEK versions [1]" in before, "轮换前 Worker 钥匙串里世界 B 只有 DEK v1")
        to = (await self.user.ok("POST", f"/worlds/{B.id}/rotation/begin"))["to_version"]
        dek2 = os.urandom(32)
        await self.user.ok("POST", f"/worlds/{B.id}/keys", json=self.me.wrap_body(B.id, dek2, to))
        await self.user.ok("POST", f"/worlds/{B.id}/rotation/finish")
        ok = False
        for _ in range(40):
            out = (await self.cli("status")).stdout
            if f"world {C.norm_uuid(B.id)}: DEK versions [2]" in out or f"world {C.norm_uuid(B.id)}: DEK versions [1, 2]" in out:
                ok = True
                break
            await asyncio.sleep(0.5)
        check(ok, f"收到 key_rotated 并取到 v{to} DEK", (await self.cli("status")).stdout)
        ks = json.loads((self.tmp / "keystore.json").read_text())
        deks = json.loads(ks["novelgraph-worker/deks"])
        got = C.b64d(deks[C.norm_uuid(B.id)][str(to)]) if str(to) in deks.get(C.norm_uuid(B.id), {}) else b""
        check(got == dek2, "Worker 解出的 v2 DEK 与所有者包裹的一致")

    async def scenario_revoke(self) -> None:
        step("吊销设备 → Worker 立即断开")
        t0 = time.monotonic()
        await self.user.ok("DELETE", f"/me/devices/{self.dev_id}")
        code = None
        for _ in range(60):
            code = self.worker.poll() if self.worker else None
            if code is not None:
                break
            await asyncio.sleep(0.25)
        dt = time.monotonic() - t0
        print(f"   Worker 退出码 {code}，用时 {dt:.1f}s；日志尾部:\n     " + "\n     ".join(self.worker_log().strip().splitlines()[-3:]))
        check(code == 2 and dt < 10, "吊销后 Worker 收到 revoked 并以退出码 2 退出（<10s）", (code, dt))
        async with httpx.AsyncClient() as c:
            h = (await c.get(GW + "/api/health")).json()
            check(h.get("devices") == 0, "网关上该设备连接已清除（devices=0）", h)
            r = await c.get(PROXY + "/api/v1/worker/me", headers={"Authorization": f"Bearer {self.dev_token}"})
            check(r.status_code == 401, "已吊销令牌调 /worker/me 返回 401", r.status_code)

    async def main(self) -> int:
        if not self.a.no_spawn:
            self.spawn_backend()
        if not (await wait_http(APP + "/api/health") and await wait_http(GW + "/api/health")):
            print("App/网关没起来；日志在", self.tmp)
            return 2
        try:
            async with Serve(self.ollama.app(), OLLAMA_PORT), Serve(make_proxy(), PROXY_PORT):
                await self.setup()
                await self.login_and_run()
                await self.scenario_sync_review()
                await self.scenario_sync_auto()
                await self.scenario_batch_tasks()
                await self.scenario_ask_search()
                await self.scenario_export()
                if not self.a.skip_slow:
                    await self.scenario_disabled_kind()
                await self.scenario_rotation()
                await self.scenario_revoke()
        except Exception as e:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            check(False, f"联调中断：{e}")
        finally:
            for p in [self.worker, *self.procs]:
                if p and p.poll() is None:
                    p.send_signal(signal.SIGTERM)
            await self.user.aclose()
        bad = [m for ok, m in RESULTS if not ok]
        print(f"\n==== {len(RESULTS) - len(bad)}/{len(RESULTS)} PASS；临时目录 {self.tmp}")
        for m in bad:
            print("  FAIL:", m)
        if not bad and not self.a.keep:
            shutil.rmtree(self.tmp, ignore_errors=True)
        return 1 if bad else 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--no-spawn", action="store_true", help="不启动 App/网关（假定已在 8060/8061 运行）")
    ap.add_argument("--skip-slow", action="store_true", help="跳过需要等约 25 秒的「关闭任务类型」场景")
    ap.add_argument("--keep", action="store_true", help="成功时也保留临时目录（日志、导出文件）")
    args = ap.parse_args()
    sys.exit(asyncio.run(E2E(args).main()))
