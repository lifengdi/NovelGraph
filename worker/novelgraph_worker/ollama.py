"""Ollama 客户端：/api/chat（每次显式传 num_ctx、think=false、temperature、format）与 /api/embed。"""
from __future__ import annotations

import json
from collections.abc import AsyncIterator

import httpx

EMBED_DIM = 1024


class OllamaError(Exception):
    pass


class Ollama:
    def __init__(self, base_url: str = "http://127.0.0.1:11434", model: str = "qwen3:8b", embed_model: str = "bge-m3",
                 keep_alive: str = "30m", transport: httpx.AsyncBaseTransport | None = None):
        self.model, self.embed_model, self.keep_alive = model, embed_model, keep_alive
        self._http = httpx.AsyncClient(base_url=base_url, transport=transport, timeout=httpx.Timeout(600, connect=5))

    async def aclose(self) -> None:
        await self._http.aclose()

    def _body(self, messages, num_ctx: int, temperature: float, schema: dict | None, stream: bool) -> dict:
        b = {"model": self.model, "messages": messages, "stream": stream, "think": False,
             "keep_alive": self.keep_alive, "options": {"num_ctx": num_ctx, "temperature": temperature}}
        if schema is not None:
            b["format"] = schema
        return b

    async def chat(self, messages: list[dict], *, num_ctx: int, temperature: float, schema: dict | None = None) -> str:
        try:
            r = await self._http.post("/api/chat", json=self._body(messages, num_ctx, temperature, schema, False))
        except httpx.HTTPError as e:
            raise OllamaError(f"ollama unreachable: {e}") from e
        if r.status_code >= 400:
            raise OllamaError(f"ollama HTTP {r.status_code}: {r.text[:200]}")
        return r.json().get("message", {}).get("content", "")

    async def chat_stream(self, messages: list[dict], *, num_ctx: int, temperature: float) -> AsyncIterator[str]:
        try:
            async with self._http.stream("POST", "/api/chat", json=self._body(messages, num_ctx, temperature, None, True)) as r:
                if r.status_code >= 400:
                    raise OllamaError(f"ollama HTTP {r.status_code}: {(await r.aread())[:200]!r}")
                async for line in r.aiter_lines():
                    if not line.strip():
                        continue
                    d = json.loads(line)
                    if d.get("error"):
                        raise OllamaError(d["error"])
                    piece = d.get("message", {}).get("content", "")
                    if piece:
                        yield piece
                    if d.get("done"):
                        return
        except httpx.HTTPError as e:
            raise OllamaError(f"ollama unreachable: {e}") from e

    async def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        try:
            r = await self._http.post("/api/embed", json={"model": self.embed_model, "input": texts,
                                                          "keep_alive": self.keep_alive})
        except httpx.HTTPError as e:
            raise OllamaError(f"ollama unreachable: {e}") from e
        if r.status_code >= 400:
            raise OllamaError(f"ollama HTTP {r.status_code}: {r.text[:200]}")
        out = r.json()["embeddings"]
        if len(out) != len(texts) or any(len(v) != EMBED_DIM for v in out):
            raise OllamaError(f"embedding must be {EMBED_DIM}-dim (use bge-m3)")
        return out
