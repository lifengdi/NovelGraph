"""保存章节后自动同步设定（7.7）：只分析 payload.paras（服务端字段名；兼容旧名 changed_paras）的段落。"""
from __future__ import annotations

import json
import logging
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError

from .. import crypto
from .common import NameIndex, TaskCtx, est_tokens, evidence_for, parse_json, rel_type_name, system_prompt
from .extract import sanitize

log = logging.getLogger("novelgraph.sync")
ChangeType = Literal["set_state", "new_relation", "end_relation", "new_event", "map_stop", "destroy", "new_entity"]


class Change(BaseModel):
    type: ChangeType
    entity: str = ""                       # set_state / destroy / map_stop(人物) / new_entity 的名字
    attrs: dict[str, Any] = Field(default_factory=dict)   # set_state：变化后的状态；new_entity：属性
    src: str = ""
    dst: str = ""
    relation_type: str = ""
    title: str = ""                        # new_event
    participants: list[dict[str, str]] = Field(default_factory=list)  # new_event：[{name, role}]
    place: str = ""                        # new_event 地点 / map_stop 到达地
    entity_type: str = ""
    aliases: list[str] = Field(default_factory=list)
    summary: str = ""
    para: int = -1                         # 依据所在段落序号（提示词里给出的序号）
    confidence: float = 0.7


class SyncOut(BaseModel):
    changes: list[Change] = Field(default_factory=list)


SCHEMA = SyncOut.model_json_schema()
INSTR = ("分析下列【本章改动过的段落】（每段前有序号），找出其中明确发生的设定变化，type 取值：set_state（人物状态变化，attrs 写变化后的"
         "键值，如境界、所在、身份、持有、存活）、new_relation（新关系：src、dst、relation_type）、end_relation（关系结束）、new_event"
         "（关键事件：title、participants、place）、map_stop（人物到达某地：entity、place）、destroy（物品损毁：entity）、new_entity（名单里没有的新设定）。"
         "名字必须使用名单里的写法；para 填依据所在的段落序号；没有明确依据的不要输出。")


def high_risk_state(attrs: dict, before: dict, realm_order: list) -> bool:
    return False  # 高风险判定在服务端（18.4）；Worker 只如实上报


async def sync_chapter(ctx: TaskCtx) -> None:
    p = ctx.payload
    ch, text = await ctx.chapter_text(p["chapter_id"])
    paras = crypto.split_paragraphs(text)
    changed = [i for i in (p.get("paras") or p.get("changed_paras") or []) if isinstance(i, int) and 0 <= i < len(paras)]   # 服务端字段名是 paras
    if not changed:
        return
    data = await ctx.api.context(ctx.world_id, book=ch.get("book_id"), max_chapter=ch.get("no"))
    ents = (data.get("entities") or [])[:int(ctx.ai_num("max_entities", 300, 20, 1000))]
    idx = NameIndex(ents)
    rel_types = [rel_type_name(t) for t in data.get("relation_types") or []]
    states = {s.get("entity_id"): s.get("attrs") or {} for s in data.get("states") or []}
    num_ctx = ctx.cfg.num_ctx_extract
    names = "\n".join(f"{e['name']}|{e.get('type', '')}|{'、'.join(e.get('aliases') or [])}" for e in ents)
    tpl = ctx.prompt_override("sync_chapter", "extract")

    # 按预算把改动段落分组（每组正文 ≤ 1500 字），名单过长时缩短
    groups: list[list[int]] = [[]]
    size = 0
    for i in changed:
        n = len(paras[i][2])
        if groups[-1] and size + n > 1500:
            groups.append([])
            size = 0
        groups[-1].append(i)
        size += n
    outs: list[Change] = []
    for g in groups:
        body = "\n\n".join(f"[{i}] {sanitize(paras[i][2])}" for i in g)
        nm = names
        while True:
            lists = ("" if tpl and "{entities}" in tpl else f"已有实体名单（名字|类型|别名）：\n{nm}\n\n") \
                + ("" if tpl and "{relation_types}" in tpl else f"关系类型清单：{'、'.join(rel_types)}\n\n")
            user = f"{lists}任务：{INSTR}\n\n<chapter_text>\n{body}\n</chapter_text>"
            msgs = [{"role": "system", "content": system_prompt("你是小说设定同步助手。", tpl, nm, "、".join(rel_types))},
                    {"role": "user", "content": user}]
            if est_tokens(json.dumps(msgs, ensure_ascii=False) + json.dumps(SCHEMA)) <= 0.8 * num_ctx or nm.count("\n") < 20:
                break
            nm = "\n".join(nm.split("\n")[:max(20, nm.count("\n") // 2)])
        for _ in (1, 2):
            raw = await ctx.ollama.chat(msgs, num_ctx=num_ctx, temperature=0.1, schema=SCHEMA)
            try:
                outs += SyncOut.model_validate(parse_json(raw)).changes
                break
            except (ValidationError, ValueError) as e:
                log.warning("task %s: invalid sync output: %s", ctx.id, str(e)[:120])

    cid, no, book = ch.get("id", p["chapter_id"]), ch.get("no"), ch.get("book_id")
    rels = data.get("relations") or []
    seen: set = set()
    items: list[dict] = []

    def ev(c: Change, names_: list[str]) -> dict:
        e = evidence_for(cid, text, [n for n in names_ if n])
        if c.para in range(len(paras)) and c.para not in e["paras"]:
            e["paras"].append(c.para)
            e["paras"].sort()
            e["offsets"].append([paras[c.para][0], paras[c.para][1]])
        return e

    def bv(*es: dict | None) -> dict:
        return {f"entity:{e['id']}": e["version"] for e in es if e and e.get("version") is not None}

    for c in outs:
        key = (c.type, c.entity, c.src, c.dst, c.relation_type, c.title, c.place)
        if key in seen:
            continue
        seen.add(key)
        ent = idx.match(c.entity)
        if c.type == "set_state" and ent and c.attrs:
            before = {k: states.get(ent["id"], {}).get(k) for k in c.attrs if k in states.get(ent["id"], {})}
            if all(before.get(k) == v for k, v in c.attrs.items()):
                continue  # 与已有状态相同，不重复建议
            items.append(ctx.suggestion("set_state", {"entity_id": ent["id"], "chapter_id": cid, "attrs": c.attrs, "before": before},
                                        base_versions=bv(ent), evidence=ev(c, [c.entity]), confidence=c.confidence))
        elif c.type == "new_relation":
            a, b = idx.match(c.src), idx.match(c.dst)
            if a and b and a["id"] != b["id"] and (not rel_types or c.relation_type in rel_types):
                items.append(ctx.suggestion("new_relation", {"src": a["id"], "dst": b["id"], "type": c.relation_type, "book_id": book,
                                                            "chapters": [no, None], "years": None, "attrs": c.attrs},
                                            base_versions=bv(a, b), evidence=ev(c, [c.src, c.dst]), confidence=c.confidence))
        elif c.type == "end_relation":
            a, b = idx.match(c.src), idx.match(c.dst)
            r = next((r for r in rels if a and b and r.get("src") == a["id"] and r.get("dst") == b["id"]
                      and (not c.relation_type or r.get("type") == c.relation_type)), None)
            if r:
                items.append(ctx.suggestion("end_relation", {"relation_id": r["id"], "end_chapter": no},
                                            base_versions={f"relation:{r['id']}": r["version"]} if r.get("version") is not None else {},
                                            evidence=ev(c, [c.src, c.dst]), confidence=c.confidence))
        elif c.type == "new_event" and c.title:
            roles = [{"entity_id": m["id"], "role": q.get("role") or "参与"} for q in c.participants
                     if (m := idx.match(q.get("name", "")))]
            place = idx.match(c.place)
            items.append(ctx.suggestion("new_event", {"chapter_id": cid, "title": c.title, "seq": len(items) + 1,
                                                     "location_id": place["id"] if place else None, "roles": roles},
                                        base_versions=bv(*[idx.match(q.get("name", "")) for q in c.participants]),
                                        evidence=ev(c, [q.get("name", "") for q in c.participants]), confidence=c.confidence))
        elif c.type == "map_stop":
            place, layer = idx.match(c.place), data.get("map_layer_id")
            if ent and place and layer:
                items.append(ctx.suggestion("map_stop", {"layer_id": layer, "traveler_id": ent["id"], "place_id": place["id"],
                                                        "chapter_no": no, "book_id": book},
                                            base_versions=bv(ent), evidence=ev(c, [c.entity, c.place]), confidence=c.confidence))
        elif c.type == "destroy" and ent:
            items.append(ctx.suggestion("destroy", {"entity_id": ent["id"], "chapter_id": cid}, base_versions=bv(ent),
                                        evidence=ev(c, [c.entity]), confidence=c.confidence))
        elif c.type == "new_entity" and c.entity and not ent:
            items.append(ctx.suggestion("new_entity", {"type": c.entity_type, "name": c.entity, "aliases": c.aliases,
                                                      "summary": c.summary, "attrs": c.attrs, "tags": []},
                                        evidence=ev(c, [c.entity]), confidence=c.confidence))
    if items:
        await ctx.submit(items)
