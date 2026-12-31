"""导入（8.1）：解析 -> 预览（新增 / 疑似重复 / 字段冲突）-> 提交（一个事务，版本比较 R26）。

支持：NovelGraph Markdown 导出包（YAML 头带 id，幂等）、设定 Markdown（规则解析）、JSON 全量、CSV（一类型一文件）；单文件或 zip。
JSON 全量导入只还原实体和关系（其余表是备份用途）；解析不了的表格进 `unparsed`，留给 AI 抽取。
"""
from __future__ import annotations

import asyncio
import csv
import io
import json
import re
import uuid
import zipfile
from typing import Any

import yaml
from rapidfuzz import fuzz, process
from sqlalchemy.ext.asyncio import AsyncConnection

from .. import db
from ..errors import ApiError, bad_request
from .import_outline import commit_books, ensure_books, has_outline, summarize
from .textindex import get_tokenizer

MAX_BYTES = 20 * 1024 * 1024
MAX_UNZIPPED = 60 * 1024 * 1024
MAX_FILES = 3000
RESERVED = {"id", "type", "name", "aliases", "summary", "tags", "version", "profile", "secret"}
SIMILAR = 90

# ---------- 设定 Markdown 的规则解析 ----------
FILE_TYPES = [("人物", "人物"), ("势力", "势力"), ("宗门", "势力"), ("地图", "地点"), ("地理", "地点"), ("境界", "境界"),
              ("功法", "功法"), ("法宝", "法宝"), ("灵兽", "灵兽"), ("种族", "种族")]
HEAD_TYPES = {"势力": "势力", "宗门": "势力", "门派": "势力", "地点": "地点", "地名": "地点", "人物": "人物", "姓名": "人物", "角色": "人物",
              "功法": "功法", "法宝": "法宝", "丹药": "丹药", "神通": "神通", "灵兽": "灵兽", "种族": "种族", "材料": "材料",
              "符箓": "符箓", "阵法": "阵法", "傀儡": "傀儡", "货币": "货币", "境界": "境界", "大境界": "境界", "灵根": "灵根"}
HEADING_WORDS = [("货币", "货币"), ("丹药", "丹药"), ("材料", "材料"), ("符箓", "符箓"), ("阵法", "阵法"), ("傀儡", "傀儡"),
                 ("法宝", "法宝"), ("灵兽", "灵兽"), ("功法", "功法"), ("神通", "神通")]
HEADING_ENTITY_TYPES = {"人物", "境界"}
KV_HEADERS = {"项目", "字段", "属性", "项"}
SKIP_FIRST = {"章", "章节", "阶段", "卷", "序号", "时间", "年份", "层级", "时期"}
NAME_ALT = ("规则", "名称", "名字")
SUMMARY_HEADERS = {"简介", "说明", "描述"}
ALIAS_HEADERS = {"别名", "又称", "曾用名"}
SEP = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")
CH_RE = re.compile(r"第\s*(\d+)\s*(?:[–\-~～]\s*\d+\s*)?章")
NUM_PREFIX = re.compile(r"^[一二三四五六七八九十百]+[、.．]\s*")


def _clean(s: str) -> str:
    return re.sub(r"[*`]", "", s).strip()


def _cells(line: str) -> list[str]:
    line = line.strip()
    if line.startswith("|"):
        line = line[1:]
    if line.endswith("|"):
        line = line[:-1]
    return [_clean(x) for x in line.split("|")]


def _split_aliases(s: str) -> list[str]:
    return [x.strip() for x in re.split(r"[、,，/;；]", s) if x.strip()]


def _file_type(fname: str) -> str | None:
    base = fname.rsplit("/", 1)[-1]
    return next((t for k, t in FILE_TYPES if k in base), None)


def parse_rule_markdown(fname: str, text: str) -> tuple[list[dict], list[dict]]:
    lines = text.splitlines()
    ftype = _file_type(fname)
    stack: list[tuple[int, str]] = []
    cands: list[dict] = []
    unparsed: list[dict] = []
    cur: dict | None = None          # 当前标题实体
    in_code = False
    i = 0

    def group() -> str | None:
        for lv in (2, 1):
            for l, t in reversed(stack):
                if l == lv:
                    return NUM_PREFIX.sub("", t)
        return None

    def heading_text() -> str:
        return " ".join(t for _, t in stack)

    while i < len(lines):
        ln = lines[i]
        if ln.strip().startswith("```"):
            in_code = not in_code
            i += 1
            continue
        if in_code:
            i += 1
            continue
        m = re.match(r"^(#{1,6})\s+(.*\S)\s*$", ln)
        if m:
            lv, title = len(m.group(1)), _clean(m.group(2))
            while stack and stack[-1][0] >= lv:
                stack.pop()
            stack.append((lv, title))
            cur = None
            if lv == 3 and ftype in HEADING_ENTITY_TYPES:
                nm = re.split(r"[（(]", title, 1)
                name = NUM_PREFIX.sub("", nm[0]).strip()
                attrs = {}
                if len(nm) > 1 and nm[1].strip("）) "):
                    attrs["备注"] = nm[1].rstrip("）) ").strip()
                if name:
                    cur = {"type": ftype, "name": name, "aliases": [], "summary": None, "attrs": attrs, "tags": [], "group": group(),
                           "anchor": (int(a.group(1)) if (a := CH_RE.search(title)) else None), "source": {"file": fname, "line": i + 1}, "_text": []}
                    cands.append(cur)
            i += 1
            continue
        if ln.lstrip().startswith("|") and i + 1 < len(lines) and SEP.match(lines[i + 1]):
            header = _cells(ln)
            rows = []
            j = i + 2
            while j < len(lines) and lines[j].lstrip().startswith("|"):
                rows.append(_cells(lines[j]))
                j += 1
            _table(fname, header, rows, i + 1, cur, ftype, heading_text(), group(), cands, unparsed)
            i = j
            continue
        if cur is not None and ln.strip() and not ln.lstrip().startswith(">") and not re.fullmatch(r"\s*\*\*.*\*\*\s*", ln):
            cur["_text"].append(re.sub(r"^\s*[-*]\s+", "", _clean(ln)))
        i += 1
    for c in cands:
        t = c.pop("_text", [])
        if t and not c["summary"]:
            c["summary"] = "；".join(x for x in t if x and not x.endswith("："))[:500]
    return _merge_same(cands), unparsed


def _table(fname, header, rows, line, cur, ftype, heading, group, cands, unparsed) -> None:
    def skip(reason: str):
        unparsed.append({"file": fname, "line": line, "heading": heading, "header": header, "rows": len(rows), "reason": reason})

    if len(header) == 2 and header[0] in KV_HEADERS:
        if cur is None:
            return skip("键值表没有对应的标题实体")
        for r in rows:
            if len(r) >= 2 and r[0] and r[1] not in ("", "—", "-"):
                cur["attrs"][r[0]] = r[1]
                if a := CH_RE.search(r[1]):
                    cur["anchor"] = cur["anchor"] or int(a.group(1))
        return
    first = header[0]
    name_col, id_col, etype = 0, None, None
    heading_type = next((t for k, t in HEADING_WORDS if k in heading), None)
    if first == "编号":
        alt = next((k for k in NAME_ALT if k in header), None)
        if alt is None:
            return skip("编号表没有名称列")
        name_col, id_col = header.index(alt), 0
        etype = "规则" if alt == "规则" else heading_type or ftype
    elif first in SKIP_FIRST:
        return skip("时间线/序号类表格，不是实体")
    elif heading_type and heading_type in header:
        etype, name_col = heading_type, header.index(heading_type)
    elif first in HEAD_TYPES:
        etype = HEAD_TYPES[first]
    elif (h := next((h for h in header if h in HEAD_TYPES), None)):
        etype, name_col = HEAD_TYPES[h], header.index(h)
    else:
        etype = heading_type or ftype
    if not etype:
        return skip("判断不了实体类型")
    for r in rows:
        if len(r) <= name_col:
            continue
        name = r[name_col]
        if not name or name in ("—", "-"):
            continue
        attrs, aliases, summary, anchor = {}, [], None, None
        for k, (h, v) in enumerate(zip(header, r)):
            if k == name_col or not h or v in ("", "—", "-"):
                continue
            if h in ALIAS_HEADERS:
                aliases += _split_aliases(v)
            elif h in SUMMARY_HEADERS:
                summary = v
            else:
                attrs[h] = v
            if (a := CH_RE.search(v)) and anchor is None:
                anchor = int(a.group(1))
        cands.append({"type": etype, "name": name, "aliases": aliases, "summary": summary, "attrs": attrs, "tags": [], "group": group,
                      "anchor": anchor, "source": {"file": fname, "line": line}})


def _merge_same(cands: list[dict]) -> list[dict]:
    out: dict[tuple, dict] = {}
    for c in cands:
        k = (c["type"], c["name"])
        if k not in out:
            out[k] = c
            continue
        o = out[k]
        for a, v in c["attrs"].items():
            o["attrs"].setdefault(a, v)
        o["aliases"] = list(dict.fromkeys(o["aliases"] + c["aliases"]))
        o["summary"] = o["summary"] or c["summary"]
        o["anchor"] = o["anchor"] or c["anchor"]
    for c in out.values():
        if c.get("group"):
            c["tags"] = [c["group"]]
    return list(out.values())


# ---------- NovelGraph Markdown / JSON / CSV ----------
FM = re.compile(r"\A---\s*\n(.*?)\n---\s*\n?(.*)\Z", re.S)


def _rel_item(src_id, src_name, d: dict) -> dict:
    return {"id": _s(d.get("id")), "src_id": _s(src_id), "src_name": src_name, "dst_id": _s(d.get("to_id") or d.get("dst_id")),
            "dst_name": d.get("to") or d.get("dst_name"), "type": d.get("type"), "book": d.get("book"), "book_id": _s(d.get("book_id")),
            "chapters": d.get("chapters"), "years": d.get("years"), "attrs": d.get("attrs") or {}}


def _s(x):
    return None if x in (None, "") else str(x)


def parse_ng_markdown(fname: str, text: str) -> tuple[dict | None, list[dict]]:
    m = FM.match(text)
    if not m:
        return None, []
    try:
        h = yaml.safe_load(m.group(1))
    except yaml.YAMLError as e:
        raise bad_request(f"{fname} 的 YAML 头解析失败", error=str(e)[:200])
    if not isinstance(h, dict) or "name" not in h or "type" not in h:
        return None, []
    body = m.group(2).strip()
    cand = {"id": _s(h.get("id")), "type": str(h["type"]), "name": str(h["name"]), "aliases": [str(x) for x in h.get("aliases") or []],
            "summary": body or h.get("summary"), "attrs": h.get("attrs") or {}, "tags": [str(x) for x in h.get("tags") or []],
            "version": h.get("version"), "profile": h.get("profile"), "secret": h.get("secret"), "group": None, "anchor": None,
            "source": {"file": fname}}
    rels = [_rel_item(cand["id"], cand["name"], r) for r in h.get("relations") or [] if isinstance(r, dict)]
    return cand, rels


def _cand_json(d: dict, src: str) -> dict:
    return {"id": _s(d.get("id")), "type": d["type"], "name": d["name"], "aliases": d.get("aliases") or [], "summary": d.get("summary"),
            "attrs": d.get("attrs") or {}, "tags": d.get("tags") or [], "version": d.get("version"), "profile": d.get("profile") or None,
            "secret": d.get("secret"), "group": None, "anchor": None, "source": {"file": src}}


def parse_json(fname: str, raw: bytes) -> tuple[list[dict], list[dict], list[dict], list[dict]]:
    try:
        d = json.loads(raw)
    except ValueError as e:
        raise bad_request(f"{fname} 不是合法的 JSON", error=str(e)[:200])
    if not isinstance(d, dict) or not isinstance(d.get("entities"), list):
        raise bad_request("不是 NovelGraph JSON 全量格式（缺少 entities）")
    ents = [_cand_json(e, fname) for e in d["entities"] if isinstance(e, dict) and e.get("name") and e.get("type")]
    names = {str(e["id"]): e.get("name") for e in d["entities"] if isinstance(e, dict) and e.get("id")}
    books = [{**b, "id": _s(b.get("id")), "name": b.get("name")} for b in d.get("books") or [] if isinstance(b, dict)]
    bnames = {str(b["id"]): b["name"] for b in books if b.get("id")}
    # 关系可用 ID（src/dst，全量导出格式）或名字（src_name/dst_name，手写导入包）引用；书可用 book_id 或书名 book
    rels = [_rel_item(r.get("src"), names.get(str(r.get("src"))) or r.get("src_name"),
                      {**r, "to_id": r.get("dst"), "to": names.get(str(r.get("dst"))) or r.get("dst_name"),
                       "book": bnames.get(str(r.get("book_id"))) or r.get("book")})
            for r in d.get("relations") or [] if isinstance(r, dict)]
    rtypes = [r for r in d.get("relation_types") or [] if isinstance(r, dict)]
    return ents, rels, books, rtypes


def parse_csv(fname: str, raw: bytes) -> tuple[list[dict], list[dict]]:
    rd = csv.DictReader(io.StringIO(raw.decode("utf-8-sig")))
    stem = fname.rsplit("/", 1)[-1].rsplit(".", 1)[0]
    ents, rels = [], []
    if stem == "relations" or (rd.fieldnames and "src" in rd.fieldnames and "dst" in rd.fieldnames):
        for r in rd:
            rels.append({"id": _s(r.get("id")), "src_id": _s(r.get("src_id")), "src_name": r.get("src"), "dst_id": _s(r.get("dst_id")),
                         "dst_name": r.get("dst"), "type": r.get("type"), "book": _s(r.get("book")), "book_id": None,
                         "chapters": _s(r.get("chapters")), "years": _s(r.get("years")), "attrs": {}})
        return [], rels
    for r in rd:
        name = (r.get("name") or "").strip()
        if not name:
            continue
        attrs = {k: v for k, v in r.items() if k and k not in RESERVED and v not in (None, "")}
        ents.append({"id": _s(r.get("id")), "type": (r.get("type") or stem).strip(), "name": name,
                     "aliases": [x for x in (r.get("aliases") or "").split("|") if x], "summary": _s(r.get("summary")), "attrs": attrs,
                     "tags": [x for x in (r.get("tags") or "").split("|") if x], "version": int(r["version"]) if (r.get("version") or "").isdigit() else None,
                     "profile": None, "secret": None, "group": None, "anchor": None, "source": {"file": fname}})
    return ents, []


def parse_upload(filename: str, raw: bytes) -> dict:
    """返回 {format, entities, relations, books, unparsed, files}。"""
    if len(raw) > MAX_BYTES:
        raise ApiError(413, "too_large", "导入文件太大")
    files: list[tuple[str, bytes]] = []
    low = filename.lower()
    if low.endswith(".zip"):
        try:
            z = zipfile.ZipFile(io.BytesIO(raw))
        except zipfile.BadZipFile:
            raise bad_request("不是合法的 zip 文件")
        infos = [x for x in z.infolist() if not x.is_dir() and not x.filename.startswith("__MACOSX")]
        if len(infos) > MAX_FILES or sum(x.file_size for x in infos) > MAX_UNZIPPED:
            raise ApiError(413, "too_large", "压缩包解压后太大或文件太多")
        files = [(x.filename, z.read(x)) for x in infos if x.filename.lower().endswith((".md", ".markdown", ".csv", ".json"))]
    else:
        files = [(filename, raw)]
    ents: list[dict] = []
    rels: list[dict] = []
    books: list[dict] = []
    unparsed: list[dict] = []
    kinds: set[str] = set()
    rule_cands: list[dict] = []
    rtypes: list[dict] = []
    for name, data in sorted(files):
        lw = name.lower()
        if lw.endswith(".json"):
            e, r, b, t = parse_json(name, data)
            ents += e; rels += r; books += b; rtypes += t; kinds.add("json")   # noqa: E702
        elif lw.endswith(".csv"):
            e, r = parse_csv(name, data)
            ents += e; rels += r; kinds.add("csv")   # noqa: E702
        else:
            text = data.decode("utf-8-sig", errors="replace")
            cand, r = parse_ng_markdown(name, text)
            if cand:
                ents.append(cand); rels += r; kinds.add("novelgraph-markdown")   # noqa: E702
            elif name.rsplit("/", 1)[-1].startswith("_"):
                continue
            else:
                c, u = parse_rule_markdown(name, text)
                rule_cands += c; unparsed += u; kinds.add("markdown")   # noqa: E702
    ents += _merge_same(rule_cands) if rule_cands else []
    if not files:
        raise bad_request("没有可导入的文件（支持 .md .csv .json，或包含它们的 zip）")
    for i, e in enumerate(ents):
        e["idx"] = i
    return {"format": "+".join(sorted(kinds)), "files": len(files), "entities": ents, "relations": rels, "books": books, "unparsed": unparsed,
            "relation_types": rtypes}


# ---------- 预览 ----------
def _eq(a: Any, b: Any) -> bool:
    return a == b or str(a) == str(b)


def diff_fields(ex: dict, c: dict) -> list[dict]:
    d = []
    if c["type"] != ex["type"]:
        d.append({"field": "type", "old": ex["type"], "new": c["type"]})
    if c.get("summary") not in (None, "") and not _eq(c["summary"], ex.get("summary") or ""):
        d.append({"field": "summary", "old": ex.get("summary"), "new": c["summary"]})
    for f in ("aliases", "tags"):
        if c.get(f) and set(c[f]) != set(ex.get(f) or []):
            d.append({"field": f, "old": ex.get(f), "new": c[f]})
    for k, v in (c.get("attrs") or {}).items():
        if not _eq((ex.get("attrs") or {}).get(k), v):
            d.append({"field": f"attrs.{k}", "old": (ex.get("attrs") or {}).get(k), "new": v})
    if c.get("name") and c["name"] != ex["name"]:
        d.append({"field": "name", "old": ex["name"], "new": c["name"]})
    return d


COLS = "id, type, name, aliases, summary, attrs, tags, version"


async def classify(c: AsyncConnection, w: uuid.UUID, ents: list[dict]) -> list[dict]:
    live = await db.rows(c, f"SELECT {COLS} FROM entity WHERE world_id = :w AND deleted_at IS NULL", w=w)
    trashed = {str(r["id"]) for r in await db.rows(c, "SELECT id FROM entity WHERE world_id = :w AND deleted_at IS NOT NULL", w=w)}
    return await asyncio.to_thread(_classify, ents, live, trashed)     # 设定多时要算十几秒，不能占住事件循环


def _classify(ents: list[dict], live: list[dict], trashed: set[str]) -> list[dict]:
    by_id = {str(r["id"]): r for r in live}
    by_type: dict[str, tuple[list[dict], list[str]]] = {}
    for r in live:
        rs, ns = by_type.setdefault(r["type"], ([], []))
        rs.append(r)
        ns.append(r["name"])
    by_name: dict[tuple, dict] = {}
    for r in live:
        by_name.setdefault((r["type"], r["name"]), r)
        for a in r["aliases"] or []:
            by_name.setdefault((r["type"], a), r)
    out = []
    for e in ents:
        item = {"idx": e["idx"], "type": e["type"], "name": e["name"], "id": e.get("id"), "group": e.get("group"), "source": e.get("source"),
                "diffs": [], "existing": None, "similar": []}
        ex = by_id.get(e["id"]) if e.get("id") else None
        if e.get("id") and ex is None and e["id"] in trashed:
            item.update(status="trashed", action="skip", note="这个 ID 的对象在回收站里，请先恢复")
        elif ex is not None:
            item["existing"] = {"id": ex["id"], "version": ex["version"], "name": ex["name"]}
            item["diffs"] = diff_fields(ex, e)
            fv = e.get("version")
            if not item["diffs"]:
                item.update(status="unchanged", action="skip")
            elif fv is None or fv < ex["version"]:
                item.update(status="conflict", action="skip")      # 文件基于旧版本：字段冲突，默认不覆盖
            else:
                item.update(status="update", action="merge")
        elif e.get("id") is None and (ex := by_name.get((e["type"], e["name"]))) is not None:
            item["existing"] = {"id": ex["id"], "version": ex["version"], "name": ex["name"]}
            item["diffs"] = diff_fields(ex, e)
            item.update(status="unchanged" if not item["diffs"] else "conflict", action="skip")
        else:
            rs, ns = by_type.get(e["type"], ([], []))
            sim = process.extract(str(e["name"]), ns, scorer=fuzz.ratio, limit=3, score_cutoff=SIMILAR)
            item["similar"] = [{"id": rs[i]["id"], "name": n, "score": round(s, 1)} for n, s, i in sim]
            item.update(status="duplicate" if item["similar"] else "new", action="skip" if item["similar"] else "create")
        out.append(item)
    return out


async def preview(c: AsyncConnection, w: uuid.UUID, data: dict) -> dict:
    items = await classify(c, w, data["entities"])
    cnt: dict[str, int] = {}
    for it in items:
        cnt[it["status"]] = cnt.get(it["status"], 0) + 1
    rels = await _rel_status(c, w, data)
    return {"summary": {"entities": len(items), **{k: cnt.get(k, 0) for k in ("new", "duplicate", "conflict", "update", "unchanged", "trashed")},
                        "relations": len(rels), "relations_new": sum(1 for r in rels if r["status"] == "new"),
                        "unparsed": len(data["unparsed"]), "outline": summarize(data.get("books") or [])},
            "format": data["format"], "items": items, "relations": rels, "unparsed": data["unparsed"]}


async def _lookups(c: AsyncConnection, w: uuid.UUID):
    ents = await db.rows(c, "SELECT id, type, name FROM entity WHERE world_id = :w AND deleted_at IS NULL", w=w)
    books = await db.rows(c, "SELECT id, name FROM book WHERE world_id = :w AND deleted_at IS NULL", w=w)
    return ents, books


async def _rel_status(c: AsyncConnection, w: uuid.UUID, data: dict) -> list[dict]:
    ents, books = await _lookups(c, w)
    ids = {str(e["id"]) for e in ents}
    names = {e["name"] for e in ents} | {e["name"] for e in data["entities"]}
    bids = {str(b["id"]) for b in books}
    bnames = {b["name"] for b in books} | {b["name"] for b in data.get("books") or [] if b.get("name") and has_outline(b)}
    have = {str(r["id"]) for r in await db.rows(c, "SELECT id FROM relation WHERE world_id = :w AND deleted_at IS NULL", w=w)}
    file_ids = {e["id"] for e in data["entities"] if e.get("id")}
    out = []
    for r in data["relations"]:
        ok = lambda i, n: (i in ids or i in file_ids) if i else (n in names)   # noqa: E731
        if r.get("id") and r["id"] in have:
            st = "exists"
        elif not ok(r.get("src_id"), r.get("src_name")) or not ok(r.get("dst_id"), r.get("dst_name")):
            st = "unresolved"
        elif (r.get("book_id") and r["book_id"] not in bids) or (not r.get("book_id") and r.get("book") and r["book"] not in bnames):
            st = "unresolved"
        else:
            st = "new"
        out.append({**{k: r.get(k) for k in ("id", "src_name", "dst_name", "type", "book", "chapters", "years")}, "status": st})
    return out


# ---------- 提交 ----------
JARR = "ARRAY(SELECT jsonb_array_elements_text(CAST(:{n} AS jsonb)))"


async def _tsv_params(c: AsyncConnection, w: uuid.UUID, tk, name: str, aliases: list[str], summary: str | None, attrs: dict) -> dict:
    def cut(s: str) -> str:
        return " ".join(t.strip().lower() for t in tk.cut_for_search(s) if t.strip())
    return {"ta": cut(" ".join([name, *aliases])), "tb": cut(summary or ""),
            "tc": cut(" ".join(str(v) for v in (attrs or {}).values() if isinstance(v, (str, int, float))))}


TSV = "setweight(to_tsvector('simple', :ta), 'A') || setweight(to_tsvector('simple', :tb), 'B') || setweight(to_tsvector('simple', :tc), 'C')"


def _range(v: Any) -> str | None:
    from ..crud import range_text
    return range_text(v)


async def commit(c: AsyncConnection, w: uuid.UUID, data: dict, actions: dict[str, Any], default: str = "auto",
                 book: uuid.UUID | None = None, with_relations: bool = True) -> dict:
    items = await classify(c, w, data["entities"])
    tk = await get_tokenizer(c, w)
    for e in data["entities"]:
        for nm in [e["name"], *e.get("aliases", [])]:
            tk.add_word(nm, freq=100000)
    created, merged, skipped, resolved = 0, 0, 0, {}
    conflicts = []
    for e, it in zip(data["entities"], items):
        a = actions.get(str(e["idx"]))
        ver = None
        if isinstance(a, dict):
            ver, fields, a = a.get("version"), a.get("fields"), a.get("action")
        else:
            fields = None
        a = a or (it["action"] if default == "auto" else default)
        if a not in ("create", "merge", "skip"):
            raise bad_request("action 只能是 create / merge / skip", idx=e["idx"], got=a)
        ex = it["existing"]
        if ex is not None:
            row = await db.one(c, "SELECT version FROM entity WHERE id = :id AND world_id = :w FOR UPDATE", id=ex["id"], w=w)
            if ver is not None and row and row["version"] != ver:
                conflicts.append({"idx": e["idx"], "id": ex["id"], "expected": ver, "current": row["version"]})
                continue
        if a == "skip" or it["status"] == "trashed":
            skipped += 1
            if ex:
                resolved[e["idx"]] = ex["id"]
            continue
        if a == "merge":
            if ex is None:
                raise bad_request("没有可合并的现有对象", idx=e["idx"], name=e["name"])
            cur = await db.one(c, f"SELECT {COLS}, profile, secret FROM entity WHERE id = :id", id=ex["id"])
            want = {d["field"] for d in it["diffs"]} if not fields else set(fields)
            new = {"type": cur["type"], "name": cur["name"], "aliases": list(cur["aliases"] or []), "summary": cur["summary"],
                   "attrs": dict(cur["attrs"] or {}), "tags": list(cur["tags"] or [])}
            for d in it["diffs"]:
                f = d["field"]
                if f not in want:
                    continue
                if f.startswith("attrs."):
                    new["attrs"][f[6:]] = d["new"]
                elif f in ("aliases", "tags"):
                    new[f] = list(dict.fromkeys(new[f] + d["new"]))
                else:
                    new[f] = d["new"]
            tp = await _tsv_params(c, w, tk, new["name"], new["aliases"], new["summary"], new["attrs"])
            n = await db.execute(c, f"""UPDATE entity SET type = :type, name = :name, aliases = {JARR.format(n='aliases')}, summary = :summary,
                                        attrs = CAST(:attrs AS jsonb), tags = {JARR.format(n='tags')}, search_tsv = {TSV}
                                        WHERE id = :id AND world_id = :w AND version = :v""",
                                 id=ex["id"], w=w, v=cur["version"], **new, **tp)
            if not n:
                raise ApiError(409, "version_conflict", "对象已被别人修改，请重新预览", {"idx": e["idx"]})
            merged += 1
            resolved[e["idx"]] = ex["id"]
            continue
        # create
        tags = list(dict.fromkeys(e.get("tags") or []))
        tp = await _tsv_params(c, w, tk, e["name"], e.get("aliases") or [], e.get("summary"), e.get("attrs") or {})
        eid = e.get("id") if (ex is None and e.get("id")) else None
        row = None
        for _ in range(2):
            eid = eid or str(uuid.uuid4())
            row = await db.one(c, f"""INSERT INTO entity (id, world_id, type, name, aliases, summary, attrs, tags, profile, secret, search_tsv, created_at)
                                      VALUES (:id, :w, :type, :name, {JARR.format(n='aliases')}, :summary, CAST(:attrs AS jsonb),
                                              {JARR.format(n='tags')}, CAST(:profile AS jsonb), :secret, {TSV}, clock_timestamp())
                                      ON CONFLICT (id) DO NOTHING RETURNING id""",
                               id=eid, w=w, type=e["type"], name=e["name"], aliases=e.get("aliases") or [], summary=e.get("summary"),
                               attrs=e.get("attrs") or {}, tags=tags, profile=e.get("profile") or {}, secret=e.get("secret"), **tp)
            if row:
                break
            eid = None        # ID 已被别处占用（别的世界看不见）：换一个新 ID
        created += 1
        resolved[e["idx"]] = row["id"]
        if e.get("id") and str(row["id"]) != e["id"]:
            data.setdefault("_remap", {})[e["id"]] = str(row["id"])
        if book and e.get("anchor"):
            await db.execute(c, """INSERT INTO appearance (world_id, entity_id, book_id, chapters) VALUES (:w, :e, :b, CAST(:r AS int4range))
                                   ON CONFLICT DO NOTHING""", w=w, e=row["id"], b=book, r=f"[{int(e['anchor'])},{int(e['anchor']) + 1})")
    if conflicts:
        raise ApiError(409, "version_conflict", "有对象在预览之后被修改，整批导入已回滚", {"conflicts": conflicts})
    if created or merged:      # 词典版本 +1
        await db.execute(c, "SELECT bump_dict_rev(:w)", w=w)      # 定义者函数：editor 也能 +1，且不推高 world.version（G9）
    rt_added = await _add_relation_types(c, w, data.get("relation_types") or [])
    pkg_books = [b for b in data.get("books") or [] if b.get("name") and has_outline(b)]
    made = await ensure_books(c, w, pkg_books) if pkg_books else 0
    rel_stats = await _write_relations(c, w, data, resolved) if with_relations else {"created": 0, "skipped": 0, "unresolved": 0}
    out = {"created": created, "merged": merged, "skipped": skipped, "relations": rel_stats}
    if rt_added is not None:
        out["relation_types_added"] = rt_added
    if pkg_books:
        by_name = {r["name"]: r["id"] for r in await db.rows(c, "SELECT id, name FROM entity WHERE world_id = :w AND deleted_at IS NULL "
                                                              "ORDER BY created_at DESC", w=w)}
        for e in data["entities"]:
            if e["idx"] in resolved:
                by_name[e["name"]] = resolved[e["idx"]]
        out["outline"] = await commit_books(c, w, pkg_books, by_name, made)
    return out


async def _add_relation_types(c: AsyncConnection, w: uuid.UUID, items: list) -> int | None:
    """包里带的关系类型：只补世界里还没有的，不改已有定义。只有所有者能改，编辑者导入时静默跳过（返回 None）。"""
    if not items:
        return None
    s = await db.scalar(c, "SELECT settings FROM world WHERE id = :w FOR UPDATE", w=w) or {}
    cur = list(s.get("relation_types") or [])
    have = {r.get("name") for r in cur}
    add = []
    for r in items:
        if not isinstance(r, dict) or not isinstance(r.get("name"), str) or not 0 < len(r["name"]) <= 30 or r["name"] in have:
            continue
        add.append({"name": r["name"], "symmetric": bool(r.get("symmetric")), "temporal": bool(r.get("temporal")),
                    "exclusive": bool(r.get("exclusive")), "src_types": [str(x) for x in r.get("src_types") or []],
                    "dst_types": [str(x) for x in r.get("dst_types") or []], "color": str(r.get("color") or "#888888")[:9]})
        have.add(r["name"])
    if not add:
        return 0
    n = await db.execute(c, """UPDATE world SET settings = jsonb_set(settings, '{relation_types}', CAST(:r AS jsonb), true)
                                WHERE id = :w""", r=cur + add, w=w)
    return len(add) if n else None


async def _write_relations(c: AsyncConnection, w: uuid.UUID, data: dict, resolved: dict) -> dict:
    ents, books = await _lookups(c, w)
    by_name: dict[str, list] = {}
    for e in ents:
        by_name.setdefault(e["name"], []).append(e["id"])
    ids = {str(e["id"]) for e in ents}
    remap = data.get("_remap", {})
    bname = {b["name"]: b["id"] for b in books}
    bids = {str(b["id"]) for b in books}
    file_name_to_id = {}
    for e in data["entities"]:
        if e["idx"] in resolved:
            file_name_to_id.setdefault(e["name"], resolved[e["idx"]])
            if e.get("id"):
                file_name_to_id[e["id"]] = resolved[e["idx"]]

    def res(i, n):
        if i:
            i = remap.get(i, i)
            if i in file_name_to_id:
                return file_name_to_id[i]
            if i in ids:
                return uuid.UUID(i)
            return None
        if n in file_name_to_id:
            return file_name_to_id[n]
        cand = by_name.get(n) or []
        return cand[0] if len(cand) == 1 else None

    st = {"created": 0, "skipped": 0, "unresolved": 0}
    for r in data["relations"]:
        src, dst = res(r.get("src_id"), r.get("src_name")), res(r.get("dst_id"), r.get("dst_name"))
        book_id = None
        if r.get("book_id") or r.get("book"):
            book_id = r["book_id"] if r.get("book_id") in bids else bname.get(r.get("book"))
            if book_id is None:
                st["unresolved"] += 1
                continue
        if not src or not dst or src == dst or not r.get("type"):
            st["unresolved"] += 1
            continue
        ch, yr = _range(r.get("chapters")), _range(r.get("years"))
        if book_id is None:
            ch = None
        else:
            yr = None
        rid = r.get("id")
        if rid:
            owner = await db.scalar(c, "SELECT world_id FROM relation WHERE id = :id", id=rid)
            if owner == w:
                st["skipped"] += 1          # 同一世界里已有这条关系：幂等
                continue
            if owner is not None:
                rid = None                  # ID 被别的世界占用：换新 ID
        n = await db.execute(c, """INSERT INTO relation (id, world_id, book_id, src, dst, type, chapters, years, attrs)
                                   VALUES (:id, :w, :b, :s, :d, :t, CAST(:ch AS int4range), CAST(:yr AS int4range), CAST(:a AS jsonb))
                                   ON CONFLICT DO NOTHING""",
                             id=rid or uuid.uuid4(), w=w, b=book_id, s=src, d=dst, t=r["type"], ch=ch, yr=yr, a=r.get("attrs") or {})
        st["created" if n else "skipped"] += 1
    return st


# ---------- 任务（job kind=import）：解析在请求内完成（JSON / CSV 和小文件）或由 cron 完成（大的 Markdown / zip） ----------
# 状态更新走定义者函数 job_progress()（调用者必须是任务创建者）；Web 进程不用 novel_cron（G7）
SYNC_LIMIT_BYTES = 5 * 1024 * 1024


def parse_inline(filename: str, size: int) -> bool:
    """JSON / CSV 解析很快（20MB 不到 1 秒），多大都当场解析；其他格式超过 SYNC_LIMIT_BYTES 才留给 cron。"""
    return size <= SYNC_LIMIT_BYTES or filename.lower().endswith((".json", ".csv"))


def _parse_and_store(filename: str, src: str, key: str) -> tuple[dict, int]:
    from .. import storage
    data = parse_upload(filename, storage.get(src))
    return data, storage.put(key, json.dumps(data, ensure_ascii=False, default=str).encode())


async def _progress(user_id: uuid.UUID, job_id: uuid.UUID, status: str, **kw) -> bool:
    async with db.tx("app", user_id) as c:
        return bool(await db.scalar(c, "SELECT job_progress(:j, :s, :k, :z, :e, CAST(:p AS jsonb))", j=job_id, s=status,
                                    k=kw.get("key"), z=kw.get("size"), e=kw.get("error"), p=kw.get("params")))


async def process_import_job(job_id: uuid.UUID, user_id: uuid.UUID) -> str:
    if not await _progress(user_id, job_id, "running"):
        return "skipped"
    async with db.tx("app", user_id) as c:
        job = await db.one(c, "SELECT id, world_id, params FROM job WHERE id = :j", j=job_id)
    w = job["world_id"]
    try:
        key = f"worlds/{w}/imports/{job_id}.json"
        data, size = await asyncio.to_thread(_parse_and_store, (job["params"] or {}).get("filename", "upload.md"),
                                             f"worlds/{w}/imports/{job_id}.src", key)
        await _progress(user_id, job_id, "done", key=key, size=size,
                        params={"format": data["format"], "entities": len(data["entities"]), "relations": len(data["relations"]),
                                "unparsed": len(data["unparsed"])})
        return "done"
    except Exception as e:  # noqa: BLE001
        msg = e.message if isinstance(e, ApiError) else f"{type(e).__name__}: {e}"
        await _progress(user_id, job_id, "failed", error=msg[:500])
        return "failed"
