"""导出（8.2）：markdown / json / csv / xlsx / graphml / cypher。正文永远不出现：JSON 里章节只带密文（base64）。

generate(conn, world, fmt, book) -> (bytes, filename, content_type)；同一个函数供请求内同步生成和 cron 生成使用。
"""
from __future__ import annotations

import base64
import csv
import io
import json
import re
import uuid
import zipfile
from datetime import datetime, timezone
from typing import Any

import networkx as nx
import yaml
from openpyxl import Workbook
from sqlalchemy.ext.asyncio import AsyncConnection

from .. import crud, db

FORMATS = {"markdown": ("zip", "application/zip"), "json": ("json", "application/json"), "csv": ("zip", "application/zip"),
           "xlsx": ("xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
           "graphml": ("graphml", "application/xml"), "cypher": ("cypher", "text/plain; charset=utf-8")}


def _rng(v) -> str | None:
    if v is None or getattr(v, "isempty", False):
        return None
    lo = "" if v.lower is None else v.lower
    hi = "" if v.upper is None else v.upper
    return f"[{lo},{hi})"


def _safe(name: str) -> str:
    return re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", name).strip(" .") or "_"


async def load(c: AsyncConnection, w: uuid.UUID, book: uuid.UUID | None) -> dict:
    ents = await db.rows(c, """SELECT id, type, name, aliases, summary, attrs, tags, profile, secret, version, created_at, updated_at
                                 FROM entity WHERE world_id = :w AND deleted_at IS NULL ORDER BY type, name, id""", w=w)
    books = await db.rows(c, "SELECT id, name, seq, summary, version FROM book WHERE world_id = :w AND deleted_at IS NULL ORDER BY seq, id", w=w)
    rels = await db.rows(c, """SELECT id, src, dst, type, book_id, chapters, years, attrs, version FROM relation
                                WHERE world_id = :w AND deleted_at IS NULL AND (CAST(:b AS uuid) IS NULL OR book_id = :b OR book_id IS NULL)
                                ORDER BY id""", w=w, b=book)
    if book:       # 只导出这本书里出场或有关系的实体
        keep = {r["src"] for r in rels} | {r["dst"] for r in rels}
        keep |= {r["entity_id"] for r in await db.rows(c, "SELECT entity_id FROM appearance WHERE world_id = :w AND book_id = :b AND deleted_at IS NULL", w=w, b=book)}
        ents = [e for e in ents if e["id"] in keep]
        ids = {e["id"] for e in ents}
        rels = [r for r in rels if r["src"] in ids and r["dst"] in ids]
    return {"entities": ents, "books": books, "relations": rels}


def _book_names(books) -> dict:
    return {b["id"]: b["name"] for b in books}


def to_markdown(d: dict, world: dict) -> bytes:
    names = {e["id"]: e["name"] for e in d["entities"]}
    bn = _book_names(d["books"])
    out_rels: dict[uuid.UUID, list] = {}
    for r in d["relations"]:
        item = {"id": str(r["id"]), "type": r["type"], "to": names.get(r["dst"]), "to_id": str(r["dst"])}
        if r["book_id"]:
            item["book"] = bn.get(r["book_id"])
            item["book_id"] = str(r["book_id"])
        if r["chapters"] is not None:
            item["chapters"] = _rng(r["chapters"])
        if r["years"] is not None:
            item["years"] = _rng(r["years"])
        if r["attrs"]:
            item["attrs"] = r["attrs"]
        out_rels.setdefault(r["src"], []).append(item)
    buf = io.BytesIO()
    used: set[str] = set()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("_meta.yaml", yaml.safe_dump({"format": "novelgraph-markdown", "version": 1, "world": world["name"],
                                                 "exported_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                                                 "books": [{"id": str(b["id"]), "name": b["name"], "seq": b["seq"]} for b in d["books"]]},
                                                allow_unicode=True, sort_keys=False))
        for e in d["entities"]:
            head: dict[str, Any] = {"id": str(e["id"]), "type": e["type"], "name": e["name"], "aliases": list(e["aliases"] or []),
                                    "version": e["version"], "tags": list(e["tags"] or []), "attrs": e["attrs"] or {}}
            if e["profile"]:
                head["profile"] = e["profile"]
            if e["secret"]:
                head["secret"] = e["secret"]
            if out_rels.get(e["id"]):
                head["relations"] = out_rels[e["id"]]
            path = f"{_safe(e['type'])}/{_safe(e['name'])}.md"
            if path in used:
                path = f"{_safe(e['type'])}/{_safe(e['name'])}-{str(e['id'])[:8]}.md"
            used.add(path)
            z.writestr(path, "---\n" + yaml.safe_dump(head, allow_unicode=True, sort_keys=False, default_flow_style=None, width=1000)
                       + "---\n" + (e["summary"] or "") + "\n")
    return buf.getvalue()


async def to_json(c: AsyncConnection, w: uuid.UUID, d: dict, world: dict) -> bytes:
    async def dump(sql: str, **p):
        return [crud.norm(r) for r in await db.rows(c, sql, w=w, **p)]
    data = {"format": "novelgraph-json", "version": 1, "exported_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "world": {"id": world["id"], "name": world["name"], "encrypt_body": world["encrypt_body"], "key_version": world["key_version"],
                      "calendar": world["calendar"], "settings": world["settings"]},
            "schemas": await dump("SELECT type_name, parent, body, rev FROM schema_def WHERE world_id = :w ORDER BY type_name, rev"),
            "books": [crud.norm(b) for b in d["books"]],
            "entities": [crud.norm(e) for e in d["entities"]],
            "relations": [crud.norm(r) for r in d["relations"]],
            # 正文只导出密文（base64）；明文世界的 body_plain 也不在导出里
            "chapters": await dump("""SELECT id, book_id, volume, no, title, outline, body_cipher, body_nonce, key_version, summary_cipher,
                                             word_count, world_year FROM chapter WHERE world_id = :w AND deleted_at IS NULL ORDER BY book_id, no"""),
            "appearances": await dump("SELECT entity_id, book_id, chapters, role_note FROM appearance WHERE world_id = :w AND deleted_at IS NULL"),
            "events": await dump("SELECT id, chapter_id, title, summary, summary_cipher, summary_nonce, location_id, seq FROM event WHERE world_id = :w AND deleted_at IS NULL"),
            "event_roles": await dump("SELECT event_id, entity_id, role FROM event_role WHERE world_id = :w AND deleted_at IS NULL"),
            "entity_states": await dump("SELECT entity_id, chapter_id, attrs, note, note_cipher, note_nonce FROM entity_state WHERE world_id = :w AND deleted_at IS NULL"),
            "foreshadows": await dump("SELECT id, title, plant_event, payoff_event, due_chapter, status, category, importance, description FROM foreshadow WHERE world_id = :w AND deleted_at IS NULL")}
    return json.dumps(data, ensure_ascii=False, indent=1, default=str).encode()


def _rows_by_type(d: dict) -> dict[str, tuple[list[str], list[dict]]]:
    by: dict[str, list] = {}
    for e in d["entities"]:
        by.setdefault(e["type"], []).append(e)
    out = {}
    for t, es in by.items():
        keys = sorted({k for e in es for k in (e["attrs"] or {})})
        cols = ["id", "type", "name", "aliases", "summary", "tags", "version", *[k for k in keys if k not in ("id", "type", "name", "aliases", "summary", "tags", "version")]]
        rows = []
        for e in es:
            r = {"id": str(e["id"]), "type": e["type"], "name": e["name"], "aliases": "|".join(e["aliases"] or []), "summary": e["summary"] or "",
                 "tags": "|".join(e["tags"] or []), "version": e["version"]}
            r.update({k: v for k, v in (e["attrs"] or {}).items() if k in cols})
            rows.append(r)
        out[t] = (cols, rows)
    return out


REL_COLS = ["id", "src", "src_id", "dst", "dst_id", "type", "book", "chapters", "years"]


def _rel_rows(d: dict) -> list[dict]:
    names, bn = {e["id"]: e["name"] for e in d["entities"]}, _book_names(d["books"])
    return [{"id": str(r["id"]), "src": names.get(r["src"], ""), "src_id": str(r["src"]), "dst": names.get(r["dst"], ""), "dst_id": str(r["dst"]),
             "type": r["type"], "book": bn.get(r["book_id"], "") if r["book_id"] else "", "chapters": _rng(r["chapters"]) or "",
             "years": _rng(r["years"]) or ""} for r in d["relations"]]


def to_csv_zip(d: dict) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for t, (cols, rows) in _rows_by_type(d).items():
            s = io.StringIO()
            w = csv.DictWriter(s, fieldnames=cols, extrasaction="ignore")
            w.writeheader()
            w.writerows(rows)
            z.writestr(f"{_safe(t)}.csv", "\ufeff" + s.getvalue())
        s = io.StringIO()
        w = csv.DictWriter(s, fieldnames=REL_COLS)
        w.writeheader()
        w.writerows(_rel_rows(d))
        z.writestr("relations.csv", "\ufeff" + s.getvalue())
    return buf.getvalue()


def to_xlsx(d: dict) -> bytes:
    wb = Workbook()
    wb.remove(wb.active)
    for t, (cols, rows) in _rows_by_type(d).items():
        ws = wb.create_sheet(re.sub(r"[\[\]:*?/\\]", "_", t)[:31] or "_")
        ws.append(cols)
        for r in rows:
            ws.append([r.get(k, "") for k in cols])
    ws = wb.create_sheet("关系")
    ws.append(REL_COLS)
    for r in _rel_rows(d):
        ws.append([r[k] for k in REL_COLS])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def to_graphml(d: dict) -> bytes:
    g = nx.MultiDiGraph()
    for e in d["entities"]:
        g.add_node(str(e["id"]), name=e["name"], type=e["type"], aliases="|".join(e["aliases"] or []), summary=e["summary"] or "",
                   **{f"attr_{k}": str(v) for k, v in (e["attrs"] or {}).items()})
    bn = _book_names(d["books"])
    for r in d["relations"]:
        g.add_edge(str(r["src"]), str(r["dst"]), key=str(r["id"]), type=r["type"], book=bn.get(r["book_id"], "") if r["book_id"] else "",
                   chapters=_rng(r["chapters"]) or "", years=_rng(r["years"]) or "")
    return "\n".join(nx.generate_graphml(g)).encode()


def _cy(v: Any) -> str:
    return "'" + str(v).replace("\\", "\\\\").replace("'", "\\'").replace("\n", "\\n") + "'"


def _label(s: str) -> str:
    return "`" + s.replace("`", "") + "`"


def to_cypher(d: dict) -> bytes:
    ln = ["// NovelGraph Cypher 导出：实体为节点，关系为边，区间写成属性"]
    for e in d["entities"]:
        props = {"id": str(e["id"]), "name": e["name"], "aliases": "|".join(e["aliases"] or []), "summary": e["summary"] or ""}
        props.update({f"attr_{k}": v for k, v in (e["attrs"] or {}).items() if isinstance(v, (str, int, float, bool))})
        ln.append(f"CREATE (:Entity:{_label(e['type'])} {{" + ", ".join(f"{_label(k)}: {_cy(v) if not isinstance(v, (int, float, bool)) else json.dumps(v)}" for k, v in props.items()) + "});")
    bn = _book_names(d["books"])
    for r in d["relations"]:
        p = {"id": str(r["id"]), "book": bn.get(r["book_id"], "") if r["book_id"] else "", "chapters": _rng(r["chapters"]) or "", "years": _rng(r["years"]) or ""}
        ln.append(f"MATCH (a:Entity {{id: {_cy(r['src'])}}}), (b:Entity {{id: {_cy(r['dst'])}}}) CREATE (a)-[:{_label(r['type'])} {{"
                  + ", ".join(f"{k}: {_cy(v)}" for k, v in p.items()) + "}]->(b);")
    return ("\n".join(ln) + "\n").encode()


async def generate(c: AsyncConnection, w: uuid.UUID, fmt: str, book: uuid.UUID | None = None) -> tuple[bytes, str, str]:
    if fmt not in FORMATS:
        raise ValueError(f"unknown export format {fmt}")
    world = await db.one(c, "SELECT id, name, encrypt_body, key_version, calendar, settings FROM world WHERE id = :w", w=w)
    if not world:
        raise LookupError("world not visible")
    d = await load(c, w, book)
    if fmt == "markdown":
        raw = to_markdown(d, world)
    elif fmt == "json":
        raw = await to_json(c, w, d, world)
    elif fmt == "csv":
        raw = to_csv_zip(d)
    elif fmt == "xlsx":
        raw = to_xlsx(d)
    elif fmt == "graphml":
        raw = to_graphml(d)
    else:
        raw = to_cypher(d)
    ext, ctype = FORMATS[fmt]
    return raw, f"{_safe(world['name'])}-{fmt}.{ext}", ctype


# ---------- 任务（job kind=export）：请求内同步或 cron 调用；状态更新走 novel_cron（008 起业务连接改不了 status/result_key）----------
SYNC_LIMIT = 5000       # 实体数不超过这个数就在请求里生成，否则留给 cron
EXPIRE_DAYS = 7


async def process_export_job(job_id: uuid.UUID) -> str:
    from .. import storage
    async with db.tx("cron") as cc:
        job = await db.one(cc, "UPDATE job SET status = 'running' WHERE id = :j AND kind = 'export' AND status = 'queued' RETURNING *", j=job_id)
    if not job:
        return "skipped"
    try:
        async with db.tx("cron") as cc:
            # H4：执行时再确认发起人仍是该世界的 editor 以上成员
            ok = await db.scalar(cc, "SELECT 1 FROM world_member WHERE world_id = :w AND user_id = :u AND role IN ('owner','editor')",
                                 w=job["world_id"], u=job["created_by"])
            if not ok:
                raise PermissionError("发起人已不是该世界的编辑者，导出作废")
            fmt = (job["params"] or {}).get("format", "markdown")
            book = (job["params"] or {}).get("book")
            raw, fname, _ = await generate(cc, job["world_id"], fmt, uuid.UUID(book) if book else None)
        key = f"worlds/{job['world_id']}/exports/{job_id}.{fname.rsplit('.', 1)[-1]}"
        size = storage.put(key, raw)
        async with db.tx("cron") as cc:
            await db.execute(cc, """UPDATE job SET status = 'done', result_key = :k, size_bytes = :s, error = NULL,
                                    params = params || CAST(:p AS jsonb), expires_at = now() + make_interval(days => :d) WHERE id = :j""",
                             k=key, s=size, p={"filename": fname}, d=EXPIRE_DAYS, j=job_id)
        return "done"
    except Exception as e:  # noqa: BLE001
        async with db.tx("cron") as cc:
            await db.execute(cc, "UPDATE job SET status = 'failed', error = :e WHERE id = :j", e=f"{type(e).__name__}: {e}"[:500], j=job_id)
        return "failed"


async def build_export_pack(c: AsyncConnection, w: uuid.UUID, book: uuid.UUID | None = None) -> bytes:
    """Worker export_full 用的设定类导出包（Markdown zip，不含正文）。"""
    raw, _, _ = await generate(c, w, "markdown", book)
    return raw
