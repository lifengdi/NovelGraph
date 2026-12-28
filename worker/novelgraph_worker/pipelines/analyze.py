"""summarize / classify / soft_conflict / ooc_check / dedup。"""
from __future__ import annotations

import json
import logging
from itertools import combinations

from pydantic import BaseModel, Field, ValidationError
from rapidfuzz import fuzz

from .common import SYSTEM_GUARD, NameIndex, TaskCtx, TaskError, chunk_text, evidence_for, parse_json, rel_type_name
from .extract import sanitize

log = logging.getLogger("novelgraph.analyze")


async def _ask_json(ctx: TaskCtx, model_cls, system: str, user: str):
    schema = model_cls.model_json_schema()
    msgs = [{"role": "system", "content": system + SYSTEM_GUARD}, {"role": "user", "content": user}]
    for _ in (1, 2):
        raw = await ctx.ollama.chat(msgs, num_ctx=ctx.cfg.num_ctx_extract, temperature=0.1, schema=schema)
        try:
            return model_cls.model_validate(parse_json(raw))
        except (ValidationError, ValueError) as e:
            log.warning("task %s: invalid model output: %s", ctx.id, str(e)[:120])
    return None


def _tag(text: str) -> str:
    return f"<chapter_text>\n{sanitize(text)}\n</chapter_text>"


# ---------------- summarize ----------------
class SummaryOut(BaseModel):
    summary: str


async def summarize(ctx: TaskCtx) -> None:
    ch, text = await ctx.chapter_text(ctx.payload["chapter_id"])
    parts: list[str] = []
    for s, e in chunk_text(text, size=3000, overlap=0):
        o = await _ask_json(ctx, SummaryOut, "你是小说编辑，用中文写剧情摘要，只写正文里明确发生的事。",
                            f"用 100 字以内概括下面的内容。\n\n{_tag(text[s:e])}")
        if o and o.summary.strip():
            parts.append(o.summary.strip())
    if not parts:
        raise TaskError("model produced no summary")
    if len(parts) > 1:
        o = await _ask_json(ctx, SummaryOut, "你是小说编辑，用中文写剧情摘要。", "把下面各段摘要合并成一份 200 字以内的本章摘要。\n\n" + "\n".join(parts))
        summary = o.summary.strip() if o and o.summary.strip() else "\n".join(parts)
    else:
        summary = parts[0]
    cid = ch.get("id", ctx.payload["chapter_id"])
    await ctx.submit([ctx.summary_suggestion(cid, summary, evidence={"chapter_id": cid}, confidence=0.8)])


# ---------------- 取实体资料 ----------------
async def _entity_infos(ctx: TaskCtx, ids: list[str]) -> list[dict]:
    """实体详情：payload.entities 优先，缺的向 GET /worlds/{w}/entities?ids= 取（summary、attrs、aliases、type、version）。"""
    have = {e["id"]: e for e in ctx.payload.get("entities") or []}
    missing = [i for i in ids if i not in have]
    if missing:
        for e in await ctx.api.entities(ctx.world_id, missing):
            have.setdefault(e["id"], e)
    return [have[i] for i in ids if i in have]


# ---------------- classify ----------------
class ClassifyItem(BaseModel):
    name: str
    type: str = ""
    tags: list[str] = Field(default_factory=list)
    faction: str = ""
    confidence: float = 0.7


class ClassifyOut(BaseModel):
    items: list[ClassifyItem] = Field(default_factory=list)


async def classify(ctx: TaskCtx) -> None:
    infos = await _entity_infos(ctx, ctx.payload.get("entity_ids") or [])
    if not infos:
        return
    lines = "\n".join(f"{e['name']}|{e.get('type', '')}|{'、'.join(e.get('aliases') or [])}|{(e.get('summary') or '')[:200]}" for e in infos)
    o = await _ask_json(ctx, ClassifyOut, "你是小说设定整理助手。",
                        f"为下列实体（名字|现有类型|别名|概述）给出类型、标签（≤5 个）、所属阵营（不确定就留空）。\n\n<chapter_text>\n{sanitize(lines)}\n</chapter_text>")
    idx = NameIndex(infos)
    items = []
    for it in (o.items if o else []):
        e = idx.match(it.name)
        attrs = {k: v for k, v in {"类型": it.type, "标签": it.tags, "阵营": it.faction}.items() if v}
        if e and attrs:
            bv = {f"entity:{e['id']}": e["version"]} if e.get("version") is not None else {}
            items.append(ctx.suggestion("set_attr", {"entity_id": e["id"], "attrs": attrs}, base_versions=bv, confidence=it.confidence))
    if items:
        await ctx.submit(items)


# ---------------- soft_conflict / ooc_check ----------------
class Issue(BaseModel):
    description: str
    subjects: list[str] = Field(default_factory=list)
    confidence: float = 0.6


class IssueOut(BaseModel):
    issues: list[Issue] = Field(default_factory=list)


async def _warnings(ctx: TaskCtx, category: str, system: str, instr: str, extra: str, subjects_hint: list[dict]) -> None:
    ch, text = await ctx.chapter_text(ctx.payload["chapter_id"])
    cid = ch.get("id", ctx.payload["chapter_id"])
    data_ents = (await ctx.api.context(ctx.world_id, book=ch.get("book_id"), max_chapter=ch.get("no"))).get("entities") or []
    idx = NameIndex(data_ents or subjects_hint)
    found: list[Issue] = []
    for s, e in chunk_text(text):
        o = await _ask_json(ctx, IssueOut, system, f"{instr}\n\n{extra}\n\n{_tag(text[s:e])}")
        found += o.issues if o else []
    items, seen = [], set()
    for it in found:
        if it.description in seen or not it.description.strip():
            continue
        seen.add(it.description)
        sub = [m["id"] for n in it.subjects if (m := idx.match(n))]
        items.append(ctx.encrypted_suggestion("warning", {"category": category, "subject_ids": sub}, it.description,
                                              evidence=evidence_for(cid, text, it.subjects), confidence=it.confidence))
    if items:
        await ctx.submit(items)


async def soft_conflict(ctx: TaskCtx) -> None:
    ch = await ctx.api.chapter(ctx.world_id, ctx.payload["chapter_id"])
    data = await ctx.api.context(ctx.world_id, book=ch.get("book_id"), max_chapter=ch.get("no"))
    ents = {e["id"]: e["name"] for e in data.get("entities") or []}
    st = "\n".join(f"{ents.get(s.get('entity_id'), '?')}：{json.dumps(s.get('attrs'), ensure_ascii=False)}" for s in (data.get("states") or [])[:80])
    await _warnings(ctx, "soft_conflict", "你是小说设定审校。",
                    "对照【本章之前的人物状态】，找出本章正文与之矛盾、但不违反硬规则的地方（如境界倒退、已死之人出现、位置跳变）。没有就返回空列表。",
                    f"【本章之前的人物状态】\n{st or '（无）'}", [])


async def ooc_check(ctx: TaskCtx) -> None:
    infos = await _entity_infos(ctx, ctx.payload.get("entity_ids") or [])
    prof = "\n".join(f"{e['name']}：{(e.get('summary') or '')[:300]} {json.dumps(e.get('attrs') or {}, ensure_ascii=False)}" for e in infos)
    await _warnings(ctx, "ooc", "你是小说人物一致性审校。",
                    "对照【人物设定】，找出这些人物在本章中言行明显不符合其设定的地方（OOC）。没有就返回空列表。",
                    f"【人物设定】\n{prof or '（无）'}", infos)


# ---------------- dedup ----------------
class DedupVerdict(BaseModel):
    same: bool
    confidence: float = 0.6


async def dedup(ctx: TaskCtx) -> None:
    infos = await _entity_infos(ctx, ctx.payload.get("entity_ids") or [])
    items = []
    for a, b in combinations(infos, 2):
        if a.get("type") and b.get("type") and a["type"] != b["type"]:
            continue
        na, nb = [a["name"], *(a.get("aliases") or [])], [b["name"], *(b.get("aliases") or [])]
        score = max(fuzz.ratio(x, y) for x in na for y in nb)
        if score < ctx.ai_num("dedup_similarity", 0.85, 0.5, 1) * 100 or min(len(x) for x in (a["name"], b["name"])) <= 1:
            continue
        o = await _ask_json(ctx, DedupVerdict, "你是小说设定整理助手。",
                            f"判断下面两个实体是否同一个（只依据资料）。\n\n<chapter_text>\nA：{sanitize(json.dumps(a, ensure_ascii=False)[:600])}\nB：{sanitize(json.dumps(b, ensure_ascii=False)[:600])}\n</chapter_text>")
        if not o or not o.same:
            continue
        keep, drop = (a, b) if len(a.get("aliases") or []) + len(a.get("summary") or "") >= len(b.get("aliases") or []) + len(b.get("summary") or "") else (b, a)
        bv = {f"entity:{e['id']}": e["version"] for e in (keep, drop) if e.get("version") is not None}
        items.append(ctx.suggestion("merge", {"keep_id": keep["id"], "drop_id": drop["id"]}, base_versions=bv, confidence=o.confidence))
    if items:
        await ctx.submit(items)
