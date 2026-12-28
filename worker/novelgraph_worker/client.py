"""App HTTP 客户端（前缀 /api/v1/worker，Bearer 设备令牌）。"""
from __future__ import annotations

import httpx

API_PREFIX = "/api/v1/worker"


class ApiError(Exception):
    def __init__(self, status: int, body: str = ""):
        super().__init__(f"HTTP {status}: {body[:200]}")
        self.status = status


class LeaseLost(ApiError):
    """409：租约被别人接手或已失效，Worker 立即放弃。"""


class ApiClient:
    def __init__(self, server: str, token: str, transport: httpx.AsyncBaseTransport | None = None, timeout: float = 60):
        self.server = server.rstrip("/")
        self._http = httpx.AsyncClient(base_url=self.server + API_PREFIX, transport=transport, timeout=timeout,
                                       headers={"Authorization": f"Bearer {token}"})

    async def aclose(self) -> None:
        await self._http.aclose()

    async def _req(self, method: str, path: str, **kw) -> httpx.Response:
        r = await self._http.request(method, path, **kw)
        if r.status_code == 409:
            raise LeaseLost(409, r.text)
        if r.status_code >= 400:
            raise ApiError(r.status_code, r.text)
        return r

    async def _json(self, method: str, path: str, **kw):
        return (await self._req(method, path, **kw)).json()

    async def me(self) -> dict:
        return await self._json("GET", "/me")

    async def keypair(self) -> dict:
        return await self._json("GET", "/keypair")

    async def world_keys(self, w: str) -> list[dict]:
        return await self._json("GET", f"/worlds/{w}/keys")

    async def claim(self, kinds: list[str] | None = None, skip: dict[str, list[str]] | None = None) -> dict | None:
        body: dict = {"kinds": kinds} if kinds is not None else {}
        if skip:
            body["skip"] = skip
        return (await self._json("POST", "/tasks/claim", json=body)).get("task")

    async def heartbeat(self, task_id: int, attempt: int) -> None:
        await self._req("POST", f"/tasks/{task_id}/heartbeat", json={"attempt": attempt})

    async def yield_task(self, task_id: int, attempt: int) -> None:
        await self._req("POST", f"/tasks/{task_id}/yield", json={"attempt": attempt})

    async def suggestions(self, task_id: int, attempt: int, items: list[dict]) -> None:
        await self._req("POST", f"/tasks/{task_id}/suggestions", json={"attempt": attempt, "items": items})

    async def complete(self, task_id: int, attempt: int, ok: bool, error: str | None = None) -> None:
        body: dict = {"attempt": attempt, "ok": ok}
        if error:
            body["error"] = error[:500]
        await self._req("POST", f"/tasks/{task_id}/complete", json=body)

    async def chapter(self, w: str, chapter_id: str) -> dict:
        return await self._json("GET", f"/worlds/{w}/chapters/{chapter_id}")

    async def chapters(self, w: str, book: str | None = None) -> list[dict]:
        r = await self._json("GET", f"/worlds/{w}/chapters", params={"book": book} if book else None)
        return r["items"] if isinstance(r, dict) else r

    async def entities(self, w: str, ids: list[str]) -> list[dict]:
        """实体详情（summary、attrs、aliases、type、tags、version）；一次最多 200 个。"""
        out: list[dict] = []
        for i in range(0, len(ids), 200):
            r = await self._json("GET", f"/worlds/{w}/entities", params={"ids": ",".join(ids[i:i + 200])})
            out += r["items"] if isinstance(r, dict) else r
        return out

    async def context(self, w: str, book: str | None = None, max_chapter: int | None = None) -> dict:
        p = {k: v for k, v in {"book": book, "max_chapter": max_chapter}.items() if v is not None}
        return await self._json("GET", f"/worlds/{w}/context", params=p)

    async def retrieve(self, w: str, terms: list[str], embedding: list[float], book_id: str | None,
                       max_chapter: int | None, k: int = 20) -> dict:
        return await self._json("POST", f"/worlds/{w}/retrieve", json={
            "terms": terms, "embedding": embedding, "book_id": book_id, "max_chapter": max_chapter, "k": k})

    async def embeddings(self, w: str, items: list[dict]) -> None:
        await self._req("POST", f"/worlds/{w}/embeddings", json={"items": items})

    async def export_pack(self, w: str, book: str | None = None) -> bytes:
        return (await self._req("GET", f"/worlds/{w}/export-pack", params={"book": book} if book else None)).content
