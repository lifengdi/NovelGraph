"""embed_entities（写回云端）与 embed_body（只写本地向量库）。"""
from __future__ import annotations

import hashlib
import json

from .. import crypto
from .common import TaskCtx, TaskError

BODY_CHUNK = 1500
BATCH = 16


def entity_text(e: dict) -> str:
    parts = [e.get("name", ""), "、".join(e.get("aliases") or []), e.get("summary") or ""]
    attrs = e.get("attrs") or e.get("fields") or {}
    if attrs:
        parts.append("；".join(f"{k}：{v}" for k, v in attrs.items()))
    return "\n".join(p for p in parts if p)


async def embed_entities(ctx: TaskCtx) -> None:
    ids = ctx.payload.get("entity_ids") or []
    have = {e["id"]: e for e in ctx.payload.get("entities") or []}
    missing = [i for i in ids if i not in have]
    if missing:
        for e in await ctx.api.entities(ctx.world_id, missing):
            have.setdefault(e["id"], e)
    infos = [have[i] for i in ids if i in have]
    for i in range(0, len(infos), 32):
        batch = infos[i:i + 32]
        texts = [entity_text(e) for e in batch]
        vecs = await ctx.ollama.embed(texts)
        await ctx.api.embeddings(ctx.world_id, [
            {"entity_id": e["id"], "src_hash": hashlib.sha256(t.encode()).hexdigest(), "embedding": v}
            for e, t, v in zip(batch, texts, vecs)])


async def embed_body(ctx: TaskCtx) -> None:
    cid = ctx.payload.get("chapter_id")
    if not cid:
        raise TaskError("embed_body needs payload.chapter_id")
    ch, text = await ctx.chapter_text(cid)
    h = crypto.body_hash(ctx.dek(ch["key_version"]), text)
    if ctx.vdb.chapter_hash(ctx.world_id, cid) == h:
        return  # body_hash 未变，增量跳过
    spans = [(o, text[o:o + BODY_CHUNK]) for o in range(0, len(text), BODY_CHUNK)]
    chunks: list[tuple[int, int, list[float]]] = []
    for i in range(0, len(spans), BATCH):
        part = spans[i:i + BATCH]
        vecs = await ctx.ollama.embed([t for _, t in part])
        chunks += [(o, len(t), v) for (o, t), v in zip(part, vecs)]
    ctx.vdb.replace_chapter(ctx.world_id, ch.get("book_id"), cid, ch.get("no", 0), h, chunks)
