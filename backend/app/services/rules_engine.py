"""规则引擎（5.6）：9 个内置模板，全部参数化。

执行方式：
- 每条规则在一个保存点里跑：`SET LOCAL ROLE novel_ro`（只读）+ `SET LOCAL statement_timeout = '5s'`；读完 `RESET ROLE` 再写 rule_violation。
- 同规则、同 subject_ids 的 open 违规不重复插入；用户已忽略（ignored）的也不再重新生成。
- 一期不开放插件（R32），只有下面这些模板。
"""
from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from rapidfuzz import fuzz, process
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from .. import db
from .narrative import Order, load_order

DEFAULT_REALMS = ["炼气", "筑基", "结丹", "元婴", "化神", "炼虚", "合体", "大乘", "渡劫", "真仙"]
MINOR = ["初", "中", "后", "大圆满", "圆满"]

# 各模板关心的对象类型（保存对象时只跑相关规则）
RELEVANT: dict[str, set[str]] = {
    "dead_reappears": {"entity", "entity_state", "event"},
    "realm_regress": {"entity", "entity_state", "event"},
    "item_after_destroyed": {"entity", "entity_state", "relation"},
    "age_mismatch": {"entity", "entity_state", "chapter"},
    "cross_realm_kill": {"entity", "entity_state", "event"},
    "foreshadow_overdue": {"foreshadow", "chapter"},
    "exclusive_overlap": {"relation", "entity"},
    "similar_names": {"entity"},
    "required_field": {"entity"},
}
TEMPLATES = {
    "dead_reappears": {"exempt_roles": ["回忆", "提及", "遗体", "残念"]},
    "realm_regress": {"realm_order": DEFAULT_REALMS, "allow_event_tags": ["跌境"]},
    "item_after_destroyed": {"relation_types": ["持有", "使用", "本命"]},
    "age_mismatch": {"tolerance": 1},
    "cross_realm_kill": {"max_gap": 1, "exempt_tag": "借外力", "killer_roles": ["击杀者", "击杀"],
                         "victim_roles": ["被击杀", "被杀", "死者"]},
    "foreshadow_overdue": {"grace_chapters": 0},
    "exclusive_overlap": {"relation_type": "道侣"},
    "similar_names": {"threshold": 88},
    "required_field": {"type": "人物", "field": "灵根"},
}


@dataclass
class Scope:
    """None 表示全量。"""
    entities: set[uuid.UUID] | None = None
    foreshadows: set[uuid.UUID] | None = None

    def has(self, e: uuid.UUID) -> bool:
        return self.entities is None or e in self.entities


@dataclass
class Found:
    subjects: list[uuid.UUID]
    message: str


def _dead(v: Any) -> bool:
    return v in (False, "false", "否", 0, "死亡", "已死")


def _bk(order: Order, book_id, no: int) -> str:
    c = order.by_pos.get((book_id, no))
    return f"《{c.book_name}》第 {no} 章" if c else f"第 {no} 章"


def _pos(order: Order, chapter_id) -> str:
    c = order.chapter(chapter_id)
    return f"《{c.book_name}》第 {c.no} 章" if c else "某章"


def realm_rank(value: Any, realms: list[str]) -> tuple[int, int] | None:
    """"筑基初期" -> (1, 0)；"炼气 3 层" -> (0, 3)。认不出返回 None。"""
    s = str(value or "")
    idx = next((i for i, r in enumerate(realms) if r in s), None)
    if idx is None:
        return None
    rest = s.split(realms[idx], 1)[1]
    m = re.search(r"(\d+)", rest)
    if m:
        return idx, int(m.group(1))
    for i, k in enumerate(MINOR):
        if k in rest:
            return idx, i
    return idx, 0


async def _names(c: AsyncConnection, w: uuid.UUID) -> dict[uuid.UUID, dict]:
    rs = await db.rows(c, "SELECT id, type, name, aliases, tags, attrs FROM entity WHERE world_id = :w AND deleted_at IS NULL", w=w)
    return {r["id"]: r for r in rs}


async def _states(c: AsyncConnection, w: uuid.UUID, order: Order) -> dict[uuid.UUID, list[tuple]]:
    """entity_id -> [(key, chapter, attrs)] 按叙事序。"""
    rs = await db.rows(c, "SELECT entity_id, chapter_id, attrs FROM entity_state WHERE world_id = :w AND deleted_at IS NULL", w=w)
    out: dict[uuid.UUID, list] = {}
    for r in rs:
        ch = order.chapter(r["chapter_id"])
        if ch:
            out.setdefault(r["entity_id"], []).append((ch.key, ch, r["attrs"] or {}))
    for v in out.values():
        v.sort(key=lambda x: x[0])
    return out


async def _events(c: AsyncConnection, w: uuid.UUID) -> list[dict]:
    return await db.rows(c, """SELECT e.id, e.title, e.summary, e.chapter_id, e.seq, r.entity_id, r.role
                                 FROM event e JOIN event_role r ON r.event_id = e.id AND r.deleted_at IS NULL
                                WHERE e.world_id = :w AND e.deleted_at IS NULL""", w=w)


# ---------------- 9 个模板 ----------------
async def dead_reappears(c, w, p, scope: Scope, order: Order) -> list[Found]:
    ents, states = await _names(c, w), await _states(c, w, order)
    exempt = set(p.get("exempt_roles") or [])
    death = {}
    for e, seq in states.items():
        for key, ch, a in seq:
            if _dead(a.get("存活")):
                death[e] = (key, ch)
                break
    out = []
    for r in await _events(c, w):
        e = r["entity_id"]
        if e not in death or r["role"] in exempt or e not in ents:
            continue
        ech = order.chapter(r["chapter_id"])
        if ech and ech.key > death[e][0] and (scope.has(e)):
            out.append(Found([e, r["id"]], f"{ents[e]['name']} 在{_pos(order, death[e][1].id)}死亡后，又出现在{_pos(order, r['chapter_id'])}的事件「{r['title']}」中"))
    return out


async def realm_regress(c, w, p, scope: Scope, order: Order) -> list[Found]:
    realms = p.get("realm_order") or DEFAULT_REALMS
    tags = p.get("allow_event_tags") or []
    ents, states, events = await _names(c, w), await _states(c, w, order), await _events(c, w)
    out = []
    for e, seq in states.items():
        if e not in ents or not scope.has(e):
            continue
        prev = None
        for key, ch, a in seq:
            if "境界" not in a:
                continue
            rank = realm_rank(a["境界"], realms)
            if rank is None:
                continue
            if prev and rank < prev[0]:
                excused = any(ev["entity_id"] == e and any(t in (ev["title"] or "") or t in (ev["summary"] or "") for t in tags)
                              and (ec := order.chapter(ev["chapter_id"])) and prev[1] <= ec.key <= key for ev in events)
                if not excused:
                    out.append(Found([e, ch.id], f"{ents[e]['name']} 的境界在{_pos(order, ch.id)}从「{prev[2]}」降到「{a['境界']}」，没有跌境类事件"))
            prev = (rank, key, a["境界"])
    return out


async def item_after_destroyed(c, w, p, scope: Scope, order: Order) -> list[Found]:
    ents, states = await _names(c, w), await _states(c, w, order)
    types = p.get("relation_types") or ["持有", "使用", "本命"]
    gone = {}
    for e, seq in states.items():
        for key, ch, a in seq:
            if "损毁" in str(a.get("状态", "")) or "损毁" in str(a.get("存活", "")):
                gone[e] = (key, ch)
                break
    rels = await db.rows(c, """SELECT id, src, dst, type, book_id, chapters, years FROM relation
                                WHERE world_id = :w AND deleted_at IS NULL AND type = ANY(CAST(:t AS text[]))""",
                         w=w, t="{" + ",".join('"' + x.replace('"', '') + '"' for x in types) + "}")
    out = []
    for r in rels:
        item = r["dst"] if r["dst"] in gone else r["src"] if r["src"] in gone else None
        if item is None or item not in ents or not (scope.has(item) or scope.has(r["src"]) or scope.has(r["dst"])):
            continue
        dkey, dch = gone[item]
        if r["book_id"] is not None:
            start = r["chapters"].lower if r["chapters"] is not None and r["chapters"].lower is not None else None
            if start is None:
                continue          # 全书有效的关系无法判断先后，不报
            later = order.key_at(r["book_id"], start) > dkey
        else:
            y = r["years"].lower if r["years"] is not None else None
            later = y is not None and dch.year is not None and y > dch.year
        if later:
            out.append(Found([item, r["id"]], f"物品 {ents[item]['name']} 在{_pos(order, dch.id)}损毁后，仍有「{r['type']}」关系"))
    return out


def _num(v: Any) -> float | None:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else (float(v) if isinstance(v, str) and re.fullmatch(r"\d+(\.\d+)?", v.strip()) else None)


async def age_mismatch(c, w, p, scope: Scope, order: Order) -> list[Found]:
    tol = float(p.get("tolerance", 1))
    ents, states = await _names(c, w), await _states(c, w, order)
    out = []
    for e, seq in states.items():
        if e not in ents or not scope.has(e):
            continue
        pts = [(ch, _num(a.get("年龄"))) for _, ch, a in seq if ch.year is not None and _num(a.get("年龄")) is not None]
        birth = _num(ents[e]["attrs"].get("出生年"))
        for i, (ch, age) in enumerate(pts):
            if birth is not None and abs((ch.year - birth) - age) > tol:
                out.append(Found([e, ch.id], f"{ents[e]['name']} 在{_pos(order, ch.id)}年龄 {age:g}，与出生年 {birth:g}、世界历 {ch.year} 对不上"))
            if i:
                pch, page = pts[i - 1]
                if abs((age - page) - (ch.year - pch.year)) > tol:
                    out.append(Found([e, ch.id], f"{ents[e]['name']} 从{_pos(order, pch.id)}（{page:g} 岁，{pch.year} 年）到{_pos(order, ch.id)}（{age:g} 岁，{ch.year} 年），年龄与世界历对不上"))
    return out


async def cross_realm_kill(c, w, p, scope: Scope, order: Order) -> list[Found]:
    realms, gap = p.get("realm_order") or DEFAULT_REALMS, int(p.get("max_gap", 1))
    kr, vr, ex = set(p.get("killer_roles") or []), set(p.get("victim_roles") or []), p.get("exempt_tag")
    ents, states = await _names(c, w), await _states(c, w, order)
    by_ev: dict[Any, dict] = {}
    for r in await _events(c, w):
        d = by_ev.setdefault(r["id"], {"title": r["title"], "summary": r["summary"], "chapter_id": r["chapter_id"], "k": [], "v": []})
        if r["role"] in kr:
            d["k"].append(r["entity_id"])
        if r["role"] in vr:
            d["v"].append(r["entity_id"])

    def realm_at(e, key):
        last = None
        for k, _, a in states.get(e, []):
            if k <= key and "境界" in a and (rk := realm_rank(a["境界"], realms)):
                last = rk
        return last

    out = []
    for eid, d in by_ev.items():
        ch = order.chapter(d["chapter_id"])
        if not ch:
            continue
        for k in d["k"]:
            for v in d["v"]:
                if k not in ents or v not in ents or not (scope.has(k) or scope.has(v)):
                    continue
                a, b = realm_at(k, ch.key), realm_at(v, ch.key)
                if not a or not b or b[0] - a[0] <= gap:
                    continue
                if ex and (ex in (ents[k]["tags"] or []) or ex in (d["title"] or "") or ex in (d["summary"] or "")):
                    continue
                out.append(Found([k, v, eid], f"{ents[k]['name']}（{realms[a[0]]}）在{_pos(order, ch.id)}「{d['title']}」击杀 {ents[v]['name']}（{realms[b[0]]}），"
                                              f"跨 {b[0] - a[0]} 个大境界，没有「{ex}」标记"))
    return out


async def foreshadow_overdue(c, w, p, scope: Scope, order: Order) -> list[Found]:
    grace = int(p.get("grace_chapters", 0))
    mx = {r["book_id"]: r["m"] for r in await db.rows(c, "SELECT book_id, max(no) AS m FROM chapter WHERE world_id = :w AND deleted_at IS NULL GROUP BY book_id", w=w)}
    overall = max(mx.values(), default=0)
    out = []
    for f in await db.rows(c, "SELECT id, title, due_chapter, book_id FROM foreshadow WHERE world_id = :w AND deleted_at IS NULL AND status = 'open' AND due_chapter IS NOT NULL", w=w):
        if scope.foreshadows is not None and f["id"] not in scope.foreshadows:
            continue
        now = mx.get(f["book_id"], 0) if f["book_id"] else overall
        if now > f["due_chapter"] + grace:
            out.append(Found([f["id"]], f"伏笔「{f['title']}」计划第 {f['due_chapter']} 章回收，已写到第 {now} 章仍未回收"))
    return out


def _overlap(a, b) -> bool:
    lo = max(a.lower if a is not None and a.lower is not None else -(2 ** 31), b.lower if b is not None and b.lower is not None else -(2 ** 31))
    hi = min(a.upper if a is not None and a.upper is not None else 2 ** 31, b.upper if b is not None and b.upper is not None else 2 ** 31)
    return lo < hi


async def exclusive_overlap(c, w, p, scope: Scope, order: Order) -> list[Found]:
    types = list(p.get("relation_types") or [p.get("relation_type", "道侣")])
    ents = await _names(c, w)
    rels = await db.rows(c, """SELECT id, src, dst, book_id, chapters, years, type FROM relation
                                WHERE world_id = :w AND deleted_at IS NULL AND type = ANY(CAST(:t AS text[]))""",
                         w=w, t="{" + ",".join('"' + x.replace('"', '') + '"' for x in types) + "}")
    per: dict[tuple, list] = {}
    for r in rels:
        for e, other in ((r["src"], r["dst"]), (r["dst"], r["src"])):
            per.setdefault((e, r["type"]), []).append((r, other))
    out, seen = [], set()
    for (e, t), lst in per.items():
        if e not in ents or not scope.has(e):
            continue
        for i, (r1, o1) in enumerate(lst):
            for r2, o2 in lst[i + 1:]:
                if o1 == o2 or r1["id"] == r2["id"] or r1["book_id"] != r2["book_id"]:
                    continue
                rng = (r1["chapters"], r2["chapters"]) if r1["book_id"] else (r1["years"], r2["years"])
                if _overlap(*rng) and (key := tuple(sorted((str(r1["id"]), str(r2["id"]), str(e))))) not in seen:
                    seen.add(key)
                    n1, n2 = ents.get(o1, {}).get("name", "?"), ents.get(o2, {}).get("name", "?")
                    out.append(Found(sorted([e, r1["id"], r2["id"]], key=str), f"{ents[e]['name']} 的「{t}」关系是互斥的，但与 {n1}、{n2} 的时间区间重叠"))
    return out


def similar_pairs(ents: list[dict], threshold: float, limit: int = 500) -> list[dict]:
    """疑似重复：同类型名字/别名相似度 >= threshold；跨类型只报名字完全相同。"""
    labels: list[tuple[str, dict, bool]] = []     # (文本, 实体, 是否别名)
    for e in ents:
        labels.append((e["name"], e, False))
        labels += [(a, e, True) for a in (e.get("aliases") or []) if a]
    if len(labels) < 2:
        return []
    texts = [x[0] for x in labels]
    best: dict[tuple, dict] = {}
    for i, (t, e, is_alias) in enumerate(labels):
        for t2, score, j in process.extract(t, texts, scorer=fuzz.token_set_ratio, score_cutoff=threshold, limit=None):
            if j <= i:
                continue
            e2, alias2 = labels[j][1], labels[j][2]
            if e2["id"] == e["id"]:
                continue
            cross = e["type"] != e2["type"]
            if cross and score < 100:
                continue
            k = tuple(sorted((str(e["id"]), str(e2["id"]))))
            reason = "别名相同" if score == 100 and (is_alias or alias2) else "名字相同" if score == 100 else "名字相似"
            if k not in best or score > best[k]["score"]:
                a, b = (e, e2) if str(e["id"]) < str(e2["id"]) else (e2, e)
                best[k] = {"a": {"id": a["id"], "type": a["type"], "name": a["name"]}, "b": {"id": b["id"], "type": b["type"], "name": b["name"]},
                           "score": round(score, 1), "reason": reason, "cross_type": cross, "matched": [t, t2]}
    return sorted(best.values(), key=lambda x: (-x["score"], str(x["a"]["id"]), str(x["b"]["id"])))[:limit]


async def similar_names(c, w, p, scope: Scope, order: Order) -> list[Found]:
    ents = list((await _names(c, w)).values())
    out = []
    for pr in similar_pairs(ents, float(p.get("threshold", 88))):
        a, b = pr["a"], pr["b"]
        if scope.has(a["id"]) or scope.has(b["id"]):
            out.append(Found(sorted([a["id"], b["id"]], key=str), f"名字过于相似：「{a['name']}」（{a['type']}）与「{b['name']}」（{b['type']}），相似度 {pr['score']:g}"))
    return out


async def required_field(c, w, p, scope: Scope, order: Order) -> list[Found]:
    t, f = p.get("type"), p.get("field")
    if not t or not f:
        return []
    out = []
    for e in (await _names(c, w)).values():
        if e["type"] == t and scope.has(e["id"]) and (e["attrs"] or {}).get(f) in (None, "", [], {}):
            out.append(Found([e["id"]], f"{t}「{e['name']}」缺少必填字段「{f}」"))
    return out


CHECKS: dict[str, Callable[..., Awaitable[list[Found]]]] = {
    "dead_reappears": dead_reappears, "realm_regress": realm_regress, "item_after_destroyed": item_after_destroyed,
    "age_mismatch": age_mismatch, "cross_realm_kill": cross_realm_kill, "foreshadow_overdue": foreshadow_overdue,
    "exclusive_overlap": exclusive_overlap, "similar_names": similar_names, "required_field": required_field,
}


# ---------------- 执行 ----------------
@dataclass
class RunResult:
    new: int = 0
    fixed: int = 0
    errors: list[dict] = field(default_factory=list)
    by_rule: dict[str, int] = field(default_factory=dict)      # 只列出有新增违规的规则
    ran: list[str] = field(default_factory=list)               # 实际执行过的规则模板


async def _scope_for(c: AsyncConnection, w: uuid.UUID, kind: str, ids: list[uuid.UUID]) -> Scope:
    arr = [str(i) for i in ids]
    q = lambda sql: db.rows(c, sql, w=w, ids=arr)   # noqa: E731
    J = "SELECT CAST(x AS uuid) FROM jsonb_array_elements_text(CAST(:ids AS jsonb)) x"
    if kind == "entity" or kind == "entity_state":
        return Scope(entities=set(ids))
    if kind == "relation":
        rs = await q(f"SELECT src, dst FROM relation WHERE world_id = :w AND id IN ({J})")
        return Scope(entities={x for r in rs for x in (r["src"], r["dst"])})
    if kind == "event":
        rs = await q(f"SELECT entity_id, e.location_id FROM event_role r JOIN event e ON e.id = r.event_id WHERE r.world_id = :w AND r.event_id IN ({J})")
        return Scope(entities={r["entity_id"] for r in rs} | {r["location_id"] for r in rs if r["location_id"]})
    if kind == "chapter":
        rs = await q(f"""SELECT entity_id FROM entity_state WHERE world_id = :w AND chapter_id IN ({J})
                         UNION SELECT r.entity_id FROM event_role r JOIN event e ON e.id = r.event_id WHERE r.world_id = :w AND e.chapter_id IN ({J})""")
        return Scope(entities={r["entity_id"] for r in rs}, foreshadows=None)
    if kind == "foreshadow":
        return Scope(entities=set(), foreshadows=set(ids))
    return Scope(entities=set())


async def _run_rule(c: AsyncConnection, w: uuid.UUID, rule: dict, scope: Scope, order: Order) -> list[Found]:
    """在保存点里以只读身份、5 秒超时执行；出错回滚保存点（连带恢复角色和超时设置）。"""
    async with c.begin_nested():
        await c.execute(text("SET LOCAL ROLE novel_ro"))
        await c.execute(text("SET LOCAL statement_timeout = '5s'"))
        found = await CHECKS[rule["template"]](c, w, {**TEMPLATES.get(rule["template"], {}), **(rule["params"] or {})}, scope, order)
        await c.execute(text("RESET ROLE"))          # 写违规前恢复身份；出错时回滚保存点会连带恢复
        await c.execute(text("RESET statement_timeout"))
        return found


async def run_rules(c: AsyncConnection, w: uuid.UUID, scope: Scope | None = None, kind: str | None = None,
                    full: bool = False) -> RunResult:
    res = RunResult()
    rules = await db.rows(c, """SELECT id, template, params, severity FROM rule
                                 WHERE (world_id = :w OR world_id IS NULL) AND enabled ORDER BY template, id""", w=w)
    order = await load_order(c, w)
    for rule in rules:
        if rule["template"] not in CHECKS or (kind and kind not in RELEVANT[rule["template"]]):
            continue
        try:
            found = await _run_rule(c, w, rule, scope or Scope(), order)
        except Exception as e:  # noqa: BLE001  超时或规则参数错误不拖垮其他规则
            res.errors.append({"rule_id": str(rule["id"]), "template": rule["template"], "error": type(e).__name__ + ": " + str(e)[:200]})
            continue
        n = 0
        keys = []
        for f in found:
            subj = sorted(set(f.subjects), key=str)
            keys.append(subj)
            n += await db.execute(c, """INSERT INTO rule_violation (world_id, rule_id, subject_ids, message)
                                        SELECT :w, :r, CAST(:s AS uuid[]), :m
                                         WHERE NOT EXISTS (SELECT 1 FROM rule_violation v WHERE v.rule_id = :r AND v.status IN ('open', 'ignored')
                                                             AND v.subject_ids = CAST(:s AS uuid[]))""",
                                 w=w, r=rule["id"], s="{" + ",".join(map(str, subj)) + "}", m=f.message)
        res.new += n
        res.ran.append(rule["template"])
        if n:
            res.by_rule[rule["template"]] = res.by_rule.get(rule["template"], 0) + n
        if full:      # 全量检查：这条规则不再命中的 open 违规标为 fixed
            hit = ["{" + ",".join(map(str, k)) + "}" for k in keys]
            res.fixed += await db.execute(c, """UPDATE rule_violation SET status = 'fixed'
                                                 WHERE rule_id = :r AND status = 'open' AND NOT (subject_ids::text = ANY(CAST(:h AS text[])))""",
                                          r=rule["id"], h="{" + ",".join('"' + x + '"' for x in hit) + "}")
    return res


async def run_all(c: AsyncConnection, w: uuid.UUID) -> RunResult:
    return await run_rules(c, w, None, None, full=True)


async def check_related(conn: AsyncConnection, world: uuid.UUID, kind: str, ids: list[uuid.UUID]) -> int:
    """保存对象后调用：只跑和该类对象有关的规则，只检查和这些对象有关的内容；返回新增违规数。
    conn 是调用方的业务连接（事务内）。kind: entity / entity_state / relation / event / chapter / foreshadow。"""
    ids = [uuid.UUID(str(i)) for i in ids]
    if not ids:
        return 0
    scope = await _scope_for(conn, world, kind, ids)
    return (await run_rules(conn, world, scope, kind, full=False)).new
