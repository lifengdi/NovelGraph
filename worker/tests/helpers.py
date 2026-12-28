"""测试辅助：内存钥匙串、mock App + 网关（starlette，按 docs/dev/api-worker.md）、mock Ollama。"""
from __future__ import annotations

import asyncio
import hashlib
import io
import json
import zipfile

import httpx
import keyring.errors
import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route, WebSocketRoute
from starlette.websockets import WebSocket, WebSocketDisconnect

from novelgraph_worker import crypto as C

TOKEN = "ngd_testtoken"
UID = "11111111-1111-4111-8111-111111111111"
OWNER = "22222222-2222-4222-8222-222222222222"
WID = "33333333-3333-4333-8333-333333333333"
BID = "44444444-4444-4444-8444-444444444444"
PASS = "a very long passphrase 123"


class MemoryKeyring:
    def __init__(self):
        self.d: dict = {}

    def get_password(self, s, n):
        return self.d.get((s, n))

    def set_password(self, s, n, v):
        self.d[(s, n)] = v

    def delete_password(self, s, n):
        if (s, n) not in self.d:
            raise keyring.errors.PasswordDeleteError("missing")
        del self.d[(s, n)]


async def wait_for(cond, timeout=8.0, step=0.02):
    end = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < end:
        if cond():
            return
        await asyncio.sleep(step)
    raise AssertionError("timeout waiting for condition")


class MockWorld:
    """一个用户 + 一个世界 + 一个所有者的完整加密夹具。"""

    def __init__(self, wrapper_is_owner=True, version=1):
        self.dek = bytes(range(32))
        self.kv = version
        self.salt = bytes(range(16))
        self.kek_params = {"alg": "argon2id", "m": 1024, "t": 1, "p": 1}  # 测试里降低成本；生产参数在向量里验证
        self.u_ecdh, self.u_sign = C.ec.generate_private_key(C.ec.SECP256R1()), C.ec.generate_private_key(C.ec.SECP256R1())
        self.o_ecdh, self.o_sign = C.ec.generate_private_key(C.ec.SECP256R1()), C.ec.generate_private_key(C.ec.SECP256R1())
        keys = C.PrivateKeys(C.private_pkcs8(self.u_ecdh), C.private_pkcs8(self.u_sign))
        kek = C.derive_key(PASS, self.salt, self.kek_params)
        pc, pn = C.encrypt_private_keys(kek, keys, UID, 1)
        self.keypair = {"key_no": 1, "private_cipher": C.b64e(pc), "private_nonce": C.b64e(pn), "kdf_salt": C.b64e(self.salt),
                        "kdf_params": self.kek_params, "ecdh_pub": C.b64e(C.raw_public(self.u_ecdh.public_key())),
                        "sign_pub": C.b64e(C.raw_public(self.u_sign.public_key())), "fingerprint": "x"}
        self.wrapper_is_owner = wrapper_is_owner
        self.keys_rows = [self.wrap(version)]

    def wrap(self, version, dek=None, sign=None):
        w = C.wrap_dek(dek or self.dek, WID, UID, version, 1, C.raw_public(self.u_ecdh.public_key()), sign or self.o_sign)
        o_e, o_s = C.raw_public(self.o_ecdh.public_key()), C.raw_public(self.o_sign.public_key())
        return {"key_version": version, "recipient_key_no": 1, "ephemeral_pub": C.b64e(w["ephemeral_pub"]),
                "wrapped_dek": C.b64e(w["wrapped_dek"]), "wrapped_by": OWNER, "wrapper_key_no": 1,
                "wrapper_fingerprint": C.fingerprint(o_e, o_s), "signature": C.b64e(w["signature"]),
                "wrapper_sign_pub": C.b64e(o_s), "wrapper_ecdh_pub": C.b64e(o_e), "wrapper_name": "owner",
                "wrapper_is_owner": self.wrapper_is_owner}

    def chapter(self, cid: str, no: int, text: str, book=BID, body_rev=1) -> dict:
        enc = C.encrypt_text(self.dek, text, C.aad_chapter_body(cid, book, self.kv, body_rev))
        return {"id": cid, "book_id": book, "no": no, "title": f"第{no}章", "outline": "", "key_version": self.kv, "body_rev": body_rev,
                "body_cipher": enc["cipher"], "body_nonce": enc["nonce"],
                "body_hash": C.body_hash(self.dek, text)}


class MockApp:
    def __init__(self, world: MockWorld):
        self.w = world
        self.tasks: list[dict] = []
        self.calls: list[tuple] = []           # (name, task_id, payload)
        self.suggestions: list[dict] = []
        self.completed: list[dict] = []
        self.yielded: list[int] = []
        self.lost: set[int] = set()
        self.chapters: dict[str, dict] = {}
        self.context: dict = {"entities": [], "relation_types": [], "states": [], "relations": []}
        self.retrieve_resp: dict = {"entities": []}
        self.embeddings: list = []
        self.export_pack = b""
        self.ws_in: list[dict] = []
        self.ws_clients: list[WebSocket] = []
        self.ws_connects = 0
        self.close_after_hello = 0
        self.worlds_me = [{"id": WID, "name": "测试世界", "role": "owner", "key_version": 1, "rotation": None, "encrypt_body": True}]

    def add_task(self, kind, payload=None, priority=5, tid=None) -> int:
        tid = tid or len(self.tasks) + 1
        self.tasks.append({"id": tid, "world_id": WID, "kind": kind, "payload": payload or {}, "attempt": 0, "priority": priority,
                           "status": "queued"})
        return tid

    async def push(self, msg: dict) -> None:
        for c in list(self.ws_clients):
            await c.send_text(json.dumps(msg))

    # ---- handlers ----
    def _auth(self, r: Request):
        return r.headers.get("authorization") == f"Bearer {TOKEN}"

    async def h_me(self, r):
        return JSONResponse({"user_id": UID, "username": "tester", "device_id": "dev1", "config": {}, "worlds": self.worlds_me})

    async def h_keypair(self, r):
        return JSONResponse(self.w.keypair)

    async def h_keys(self, r):
        return JSONResponse(self.w.keys_rows)

    async def h_claim(self, r: Request):
        body = await r.json()
        kinds = body.get("kinds")
        self.calls.append(("claim", None, body))
        cand = [t for t in self.tasks if t["status"] == "queued" and (kinds is None or t["kind"] in kinds)]
        if not cand:
            return JSONResponse({"task": None})
        t = min(cand, key=lambda t: (t["priority"], t["id"]))
        t["status"], t["attempt"] = "running", t["attempt"] + 1
        return JSONResponse({"task": {k: t[k] for k in ("id", "world_id", "kind", "payload", "attempt", "priority")}})

    def _fence(self, tid, attempt):
        t = next(x for x in self.tasks if x["id"] == tid)
        return t if t["status"] == "running" and t["attempt"] == attempt and tid not in self.lost else None

    async def h_heartbeat(self, r: Request):
        tid, b = int(r.path_params["tid"]), await r.json()
        self.calls.append(("heartbeat", tid, b))
        return JSONResponse({"ok": True}) if self._fence(tid, b["attempt"]) else JSONResponse({"error": "lease"}, 409)

    async def h_yield(self, r: Request):
        tid, b = int(r.path_params["tid"]), await r.json()
        t = self._fence(tid, b["attempt"])
        if not t:
            return JSONResponse({"error": "lease"}, 409)
        t["status"], t["attempt"] = "queued", t["attempt"] - 1
        self.yielded.append(tid)
        return JSONResponse({"ok": True})

    async def h_suggestions(self, r: Request):
        tid, b = int(r.path_params["tid"]), await r.json()
        if not self._fence(tid, b["attempt"]):
            return JSONResponse({"error": "lease"}, 409)
        self.suggestions += [{**i, "task_id": tid, "attempt": b["attempt"]} for i in b["items"]]
        return JSONResponse({"inserted": len(b["items"])})

    async def h_complete(self, r: Request):
        tid, b = int(r.path_params["tid"]), await r.json()
        t = self._fence(tid, b["attempt"])
        if not t:
            return JSONResponse({"error": "lease"}, 409)
        t["status"] = "done" if b["ok"] else "failed"
        self.completed.append({"task_id": tid, **b})
        return JSONResponse({"ok": True})

    async def h_chapter(self, r: Request):
        c = self.chapters.get(r.path_params["cid"])
        return JSONResponse(c) if c else JSONResponse({}, 404)

    async def h_chapters(self, r: Request):
        book = r.query_params.get("book")
        return JSONResponse([{k: c[k] for k in ("id", "no", "body_hash", "body_rev", "key_version", "book_id")} for c in self.chapters.values()
                             if not book or c["book_id"] == book])

    async def h_context(self, r: Request):
        self.calls.append(("context", None, dict(r.query_params)))
        return JSONResponse(self.context)

    async def h_entities(self, r: Request):
        ids = [i for i in r.query_params.get("ids", "").split(",") if i]
        self.calls.append(("entities", None, {"ids": ids}))
        return JSONResponse({"items": [e for e in self.context["entities"] if e["id"] in ids]})

    async def h_retrieve(self, r: Request):
        b = await r.json()
        self.calls.append(("retrieve", None, b))
        return JSONResponse(self.retrieve_resp)

    async def h_embeddings(self, r: Request):
        self.embeddings += (await r.json())["items"]
        return JSONResponse({"ok": True})

    async def h_pack(self, r: Request):
        return Response(self.export_pack, media_type="application/zip")

    async def ws(self, ws: WebSocket):
        if ws.headers.get("authorization") != f"Bearer {TOKEN}":
            await ws.close(4401)
            return
        await ws.accept()
        self.ws_connects += 1
        self.ws_clients.append(ws)
        try:
            while True:
                m = json.loads(await ws.receive_text())
                self.ws_in.append(m)
                if m["type"] == "hello" and self.close_after_hello > 0:
                    self.close_after_hello -= 1
                    await ws.close()
                    return
        except WebSocketDisconnect:
            pass
        finally:
            if ws in self.ws_clients:
                self.ws_clients.remove(ws)

    def asgi(self):
        P = "/api/v1/worker"

        def guard(fn):
            async def inner(r: Request):
                if not self._auth(r):
                    return JSONResponse({"error": "unauthorized"}, 401)
                return await fn(r)
            return inner

        R = lambda path, fn, m: Route(P + path, guard(fn), methods=[m])  # noqa: E731
        return Starlette(routes=[
            R("/me", self.h_me, "GET"), R("/keypair", self.h_keypair, "GET"), R("/worlds/{w}/keys", self.h_keys, "GET"),
            R("/tasks/claim", self.h_claim, "POST"), R("/tasks/{tid:int}/heartbeat", self.h_heartbeat, "POST"),
            R("/tasks/{tid:int}/yield", self.h_yield, "POST"), R("/tasks/{tid:int}/suggestions", self.h_suggestions, "POST"),
            R("/tasks/{tid:int}/complete", self.h_complete, "POST"), R("/worlds/{w}/chapters/{cid}", self.h_chapter, "GET"),
            R("/worlds/{w}/chapters", self.h_chapters, "GET"), R("/worlds/{w}/context", self.h_context, "GET"), R("/worlds/{w}/entities", self.h_entities, "GET"),
            R("/worlds/{w}/retrieve", self.h_retrieve, "POST"), R("/worlds/{w}/embeddings", self.h_embeddings, "POST"),
            R("/worlds/{w}/export-pack", self.h_pack, "GET"), WebSocketRoute("/worker/ws", self.ws)])


class Served:
    def __init__(self, app: MockApp):
        self.app = app
        self.server = uvicorn.Server(uvicorn.Config(app.asgi(), host="127.0.0.1", port=0, log_level="error", ws="websockets-sansio"))

    async def __aenter__(self):
        self.task = asyncio.create_task(self.server.serve())
        await wait_for(lambda: self.server.started, 10)
        self.port = self.server.servers[0].sockets[0].getsockname()[1]
        self.url = f"http://127.0.0.1:{self.port}"
        return self

    async def __aexit__(self, *a):
        self.server.should_exit = True
        await self.task


# ---------------- mock Ollama ----------------
def fake_vec(text: str) -> list[float]:
    h = hashlib.sha256(text.encode()).digest()
    return [((h[i % 32] / 255.0) - 0.5) + (0.001 * (i % 7)) for i in range(1024)]


class MockOllama:
    def __init__(self, chat_fn=None, stream_pieces=None):
        self.chat_fn = chat_fn or (lambda body: "{}")
        self.stream_pieces = stream_pieces or ["你好", "世界"]
        self.requests: list[dict] = []
        self.embed_inputs: list[str] = []

    def transport(self):
        async def handler(req: httpx.Request) -> httpx.Response:
            body = json.loads(req.content)
            self.requests.append({"path": req.url.path, **body})
            if req.url.path == "/api/embed":
                self.embed_inputs += body["input"]
                return httpx.Response(200, json={"embeddings": [fake_vec(t) for t in body["input"]]})
            if body.get("stream"):
                lines = [json.dumps({"message": {"content": p}, "done": False}) for p in self.stream_pieces]
                lines.append(json.dumps({"message": {"content": ""}, "done": True}))
                return httpx.Response(200, content="\n".join(lines).encode())
            out = self.chat_fn(body)
            if asyncio.iscoroutine(out):
                out = await out
            return httpx.Response(200, json={"message": {"content": out}, "done": True})
        return httpx.MockTransport(handler)
