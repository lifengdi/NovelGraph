"""抽取管线（7.3）：extract_entities / extract_relations。"""
from __future__ import annotations

import json
import logging
import re
from typing import Any

from pydantic import BaseModel, Field, ValidationError

from .common import (NameIndex, TaskCtx, TaskError, chunk_text, est_tokens, evidence_for, paras_in,
                     parse_json, rel_type_name, system_prompt, CHUNK, OVERLAP)

log = logging.getLogger("novelgraph.extract")
MAX_ENTITIES = 300
MIN_ENTITIES = 20


class ExEntity(BaseModel):
    name: str
    type: str = ""
    aliases: list[str] = Field(default_factory=list)
    summary: str = ""
    attrs: dict[str, Any] = Field(default_factory=dict)
    confidence: float = 0.7


class ExRelation(BaseModel):
    src: str
    dst: str
    type: str
    confidence: float = 0.7


class ExtractOut(BaseModel):
    entities: list[ExEntity] = Field(default_factory=list)
    relations: list[ExRelation] = Field(default_factory=list)


SCHEMA = ExtractOut.model_json_schema()

TASKS = {
    "entities": "从章节正文中找出出现的人物、地点、物品、势力等设定实体。entities 填名字、类型、别名、一句话概述；relations 留空。名字能对上名单里的已有实体时，必须使用名单里的写法。",
    "relations": "从章节正文中找出实体之间在本章明确出现的关系（关系类型必须取自关系类型清单），以及实体在本章新出现的属性（attrs，例如境界、所在）。实体和关系两端的名字必须使用名单里的写法。",
}


def sanitize(chunk: str) -> str:
    return re.sub(r"</?\s*chapter_text\s*>", "［标签已转义］", chunk, flags=re.I)


def build_messages(mode: str, ents: list[dict], rel_types: list[str], chunk: str, tpl: str | None = None) -> list[dict]:
    names = "\n".join(f"{e['name']}|{e.get('type', '')}|{'、'.join(e.get('aliases') or [])}" for e in ents) or "（无）"
    rels = "、".join(rel_types) or "（无）"
    # 模板里写了 {entities}/{relation_types} 就不再重复附上名单；SYSTEM_GUARD 由 system_prompt 永远追加
    lists = ("" if tpl and "{entities}" in tpl else f"已有实体名单（名字|类型|别名）：\n{names}\n\n") \
        + ("" if tpl and "{relation_types}" in tpl else f"关系类型清单：{rels}\n\n")
    user = f"{lists}任务：{TASKS[mode]}\n\n<chapter_text>\n{sanitize(chunk)}\n</chapter_text>"
    return [{"role": "system", "content": system_prompt("你是小说设定整理助手。", tpl, names, rels)}, {"role": "user", "content": user}]


def fits(msgs: list[dict], num_ctx: int) -> bool:
    return est_tokens(json.dumps(msgs, ensure_ascii=False) + json.dumps(SCHEMA)) <= 0.8 * num_ctx


def shrink(mode, ents, rel_types, chunk, num_ctx, tpl=None):
    """先缩实体名单（本书出场的在前，保留前半），再缩分块（对半拆）；返回 [(ents, chunk)]。"""
    ents = list(ents)
    while not fits(build_messages(mode, ents, rel_types, chunk, tpl), num_ctx) and len(ents) > MIN_ENTITIES:
        ents = ents[:max(MIN_ENTITIES, len(ents) // 2)]
    if fits(build_messages(mode, ents, rel_types, chunk, tpl), num_ctx) or len(chunk) <= 200:
        return [(ents, chunk)]
    mid = len(chunk) // 2
    cut = chunk.rfind("\n", 0, mid + 200)
    mid = cut if cut > mid // 2 else mid
    return shrink(mode, ents, rel_types, chunk[:mid], num_ctx, tpl) + shrink(mode, ents, rel_types, chunk[mid:], num_ctx, tpl)


async def call_model(ctx: TaskCtx, msgs: list[dict], num_ctx: int) -> ExtractOut | None:
    for attempt in (1, 2):  # 校验失败重试 1 次，再失败丢弃这一块
        raw = await ctx.ollama.chat(msgs, num_ctx=num_ctx, temperature=0.1, schema=SCHEMA)
        try:
            return ExtractOut.model_validate(parse_json(raw))
        except (ValidationError, ValueError) as e:
            log.warning("task %s: invalid model output (try %d): %s", ctx.id, attempt, str(e)[:120])
    return None


def merge(outs: list[ExtractOut]) -> ExtractOut:
    ents: dict[str, ExEntity] = {}
    rels: dict[tuple, ExRelation] = {}
    for o in outs:
        for e in o.entities:
            k = e.name.strip()
            if not k:
                continue
            if k in ents:
                m = ents[k]
                m.aliases = sorted(set(m.aliases) | set(e.aliases) - {k})
                m.summary = max(m.summary, e.summary, key=len)
                m.attrs = {**e.attrs, **m.attrs}
                m.type = m.type or e.type
                m.confidence = max(m.confidence, e.confidence)
            else:
                ents[k] = e.model_copy(update={"name": k})
        for r in o.relations:
            rels.setdefault((r.src.strip(), r.type.strip(), r.dst.strip()), r)
    return ExtractOut(entities=list(ents.values()), relations=list(rels.values()))


async def extract_pipeline(ctx: TaskCtx, mode: str) -> None:
    p = ctx.payload
    ch, text = await ctx.chapter_text(p["chapter_id"])
    data = await ctx.api.context(ctx.world_id, book=ch.get("book_id"), max_chapter=ch.get("no"))
    ents = (data.get("entities") or [])[:int(ctx.ai_num("max_entities", MAX_ENTITIES, 20, 1000))]
    rel_types = [rel_type_name(t) for t in data.get("relation_types") or []]
    num_ctx = ctx.cfg.num_ctx_extract
    tpl = ctx.prompt_override(f"extract_{mode}", "extract")
    size = int(ctx.ai_num("chunk", CHUNK, 300))
    overlap = int(ctx.ai_num("overlap", OVERLAP, 0, size // 2))
    outs: list[ExtractOut] = []
    for s, e in chunk_text(text, size, overlap):
        for sub_ents, sub in shrink(mode, ents, rel_types, text[s:e], num_ctx, tpl):
            o = await call_model(ctx, build_messages(mode, sub_ents, rel_types, sub, tpl), num_ctx)
            if o:
                outs.append(o)
    merged = merge(outs)
    idx = NameIndex(ents)
    cid = ch["id"] if "id" in ch else p["chapter_id"]
    items: list[dict] = []
    if mode == "entities":
        for e in merged.entities:
            if idx.match(e.name) or any(idx.match(a) for a in e.aliases):
                continue
            items.append(ctx.suggestion("new_entity", {"type": e.type, "name": e.name, "aliases": e.aliases, "summary": e.summary,
                                                      "attrs": e.attrs, "tags": []},
                                        evidence=evidence_for(cid, text, [e.name]), confidence=e.confidence))
    else:
        known = {(r.get("src"), r.get("type"), r.get("dst")) for r in data.get("relations") or []}
        for r in merged.relations:
            a, b = idx.match(r.src), idx.match(r.dst)
            if not a or not b or a["id"] == b["id"] or (rel_types and r.type not in rel_types) or (a["id"], r.type, b["id"]) in known:
                continue
            items.append(ctx.suggestion("new_relation", {"src": a["id"], "dst": b["id"], "type": r.type, "book_id": ch.get("book_id"),
                                                        "chapters": [ch.get("no"), None], "years": None, "attrs": {}},
                                        evidence=evidence_for(cid, text, [r.src, r.dst]), confidence=r.confidence))
        for e in merged.entities:
            m = idx.match(e.name)
            if m and e.attrs:
                bv = {f"entity:{m['id']}": m["version"]} if m.get("version") is not None else {}
                items.append(ctx.suggestion("set_attr", {"entity_id": m["id"], "attrs": e.attrs}, base_versions=bv,
                                            evidence=evidence_for(cid, text, [e.name]), confidence=e.confidence))
    if items:
        await ctx.submit(items)


async def extract_entities(ctx: TaskCtx) -> None:
    await extract_pipeline(ctx, "entities")


async def extract_relations(ctx: TaskCtx) -> None:
    await extract_pipeline(ctx, "relations")
