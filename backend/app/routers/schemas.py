"""设定类型（schema_def）、YAML 上传下载、存量校验报告、关系类型（4.1、4.2、16.4）。

schema_def.body：{"group", "display": {...}, "fields": [{"name","kind","options","required","indexed","default"}], "refs": {}}
每次保存生成新 rev（world_id + type_name + rev 唯一）；读取总是取最大 rev。
"""
from __future__ import annotations

import json
import uuid
from typing import Any

import jsonschema
import yaml
from fastapi import APIRouter, Depends, Header, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncConnection

from .. import crud, db
from ..deps import conn, require_role, world_role
from ..errors import ApiError, bad_request, not_found

router = APIRouter(tags=["schemas"])

KINDS = {"text", "longtext", "number", "enum", "multi", "bool", "ref"}
MAX_YAML = 512 * 1024


# ---------------- 字段定义 → JSON Schema ----------------
def _field_schema(f: dict) -> dict:
    k = f.get("kind", "text")
    if k in ("text", "longtext", "ref"):
        return {"type": ["string", "null"]}
    if k == "number":
        return {"type": ["number", "null"]}
    if k == "bool":
        return {"type": ["boolean", "null"]}
    if k == "enum":
        opts = list(f.get("options") or [])
        return {"enum": opts + [None, ""]} if opts else {"type": ["string", "null"]}
    if k == "multi":
        opts = list(f.get("options") or [])
        item = {"enum": opts} if opts else {"type": "string"}
        return {"type": ["array", "null"], "items": item}
    return {}


def build_json_schema(fields: list[dict]) -> dict:
    props = {f["name"]: _field_schema(f) for f in fields}
    required = [f["name"] for f in fields if f.get("required")]
    return {"type": "object", "properties": props, "required": required}


def validate_attrs(fields: list[dict], attrs: dict) -> list[dict]:
    """返回错误列表 [{"field", "message"}]。必填：键必须存在且不是 null / 空串。"""
    errs: list[dict] = []
    schema = build_json_schema(fields)
    schema = dict(schema, required=[])
    for e in jsonschema.Draft7Validator(schema).iter_errors(attrs or {}):
        errs.append({"field": ".".join(str(x) for x in e.absolute_path) or "attrs", "message": e.message})
    for f in fields:
        if f.get("required") and (attrs or {}).get(f["name"]) in (None, "", []):
            errs.append({"field": f["name"], "message": "必填"})
    return errs


def _clean_fields(fields: Any) -> list[dict]:
    if not isinstance(fields, list):
        raise bad_request("fields 必须是列表")
    out, seen = [], set()
    for f in fields:
        if not isinstance(f, dict) or not str(f.get("name", "")).strip():
            raise bad_request("每个字段都要有名字")
        name = str(f["name"]).strip()
        kind = f.get("kind", "text")
        if kind not in KINDS:
            raise bad_request(f"字段 {name} 的类型 {kind} 不支持", kinds=sorted(KINDS))
        if name in seen:
            raise bad_request(f"字段名重复：{name}")
        seen.add(name)
        out.append({"name": name, "kind": kind, "options": [str(x) for x in (f.get("options") or [])],
                    "required": bool(f.get("required", False)), "indexed": bool(f.get("indexed", False)),
                    "default": f.get("default")})
    return out


def _clean_body(body: dict) -> dict:
    b = dict(body or {})
    b["fields"] = _clean_fields(b.get("fields", []))
    b.setdefault("display", {})
    b.setdefault("refs", {})
    return b


async def latest(c: AsyncConnection, w: uuid.UUID, type_name: str, rev: int | None = None) -> dict | None:
    if rev is None:
        return await db.one(c, """SELECT id, world_id, type_name, parent, body, rev, created_at FROM schema_def
                                   WHERE world_id = :w AND type_name = :t ORDER BY rev DESC LIMIT 1""", w=w, t=type_name)
    return await db.one(c, """SELECT id, world_id, type_name, parent, body, rev, created_at FROM schema_def
                               WHERE world_id = :w AND type_name = :t AND rev = :r""", w=w, t=type_name, r=rev)


async def resolve_fields(c: AsyncConnection, w: uuid.UUID, type_name: str) -> list[dict] | None:
    """含继承的全部字段（子类型同名字段覆盖父类型）；类型不存在返回 None。"""
    chain: list[dict] = []
    name: str | None = type_name
    while name and len(chain) < 10:
        row = await latest(c, w, name)
        if not row:
            if not chain:
                return None
            break
        chain.append(row)
        name = row["parent"]
    merged: dict[str, dict] = {}
    for row in reversed(chain):
        for f in row["body"].get("fields", []):
            merged[f["name"]] = f
    return list(merged.values())


async def check_entities(c: AsyncConnection, w: uuid.UUID, type_name: str, fields: list[dict] | None = None) -> dict:
    """对存量实体按当前 schema 校验（不改数据），返回报告。"""
    fields = fields if fields is not None else (await resolve_fields(c, w, type_name) or [])
    rs = await db.rows(c, "SELECT id, name, attrs FROM entity WHERE world_id = :w AND type = :t AND deleted_at IS NULL ORDER BY name",
                       w=w, t=type_name)
    bad = []
    for r in rs:
        errs = validate_attrs(fields, r["attrs"] or {})
        if errs:
            bad.append({"id": str(r["id"]), "name": r["name"], "errors": errs})
    return {"type": type_name, "checked": len(rs), "invalid": len(bad), "items": bad[:200]}


def _out(r: dict, n_entities: int | None = None) -> dict:
    o = {"id": str(r["id"]), "type_name": r["type_name"], "parent": r["parent"], "rev": r["rev"], "body": r["body"],
         "created_at": r["created_at"]}
    if n_entities is not None:
        o["n_entities"] = n_entities
    return o


# ---------------- 接口 ----------------
@router.get("/worlds/{w}/schemas")
async def list_schemas(w: uuid.UUID, c: AsyncConnection = Depends(conn)):
    await world_role(c, w)
    rs = await db.rows(c, """
        SELECT DISTINCT ON (s.type_name) s.id, s.type_name, s.parent, s.body, s.rev, s.created_at,
               (SELECT count(*) FROM entity e WHERE e.world_id = s.world_id AND e.type = s.type_name AND e.deleted_at IS NULL) AS n
          FROM schema_def s WHERE s.world_id = :w ORDER BY s.type_name, s.rev DESC""", w=w)
    rs.sort(key=lambda r: (r["body"].get("group") or "", r["type_name"]))
    return [_out(r, r["n"]) for r in rs]


class SchemaIn(BaseModel):
    type_name: str = Field(min_length=1, max_length=40)
    parent: str | None = None
    body: dict = {}


class SchemaPatch(BaseModel):
    parent: str | None = None
    body: dict | None = None


async def _save(c: AsyncConnection, w: uuid.UUID, type_name: str, parent: str | None, body: dict) -> dict:
    body = _clean_body(body)
    if parent:
        if parent == type_name:
            raise bad_request("类型不能继承自己")
        if not await latest(c, w, parent):
            raise bad_request(f"父类型 {parent} 不存在")
    cur = await latest(c, w, type_name)
    rev = (cur["rev"] + 1) if cur else 1
    row = await db.one(c, """INSERT INTO schema_def (id, world_id, type_name, parent, body, rev)
                             VALUES (:id, :w, :t, :p, CAST(:b AS jsonb), :r)
                             RETURNING id, world_id, type_name, parent, body, rev, created_at""",
                       id=uuid.uuid4(), w=w, t=type_name, p=parent, b=body, r=rev)
    return row


@router.post("/worlds/{w}/schemas")
async def create_schema(w: uuid.UUID, body: SchemaIn, c: AsyncConnection = Depends(conn)):
    await require_role(c, w, "editor")
    if await latest(c, w, body.type_name):
        raise ApiError(409, "duplicate", f"设定类型 {body.type_name} 已存在")
    row = await _save(c, w, body.type_name, body.parent, body.body)
    return {**_out(row), "report": await check_entities(c, w, body.type_name)}


@router.get("/worlds/{w}/schemas/yaml")
async def download_all_yaml(w: uuid.UUID, c: AsyncConnection = Depends(conn)):
    await world_role(c, w)
    rs = await db.rows(c, """SELECT DISTINCT ON (type_name) type_name, parent, body, rev FROM schema_def
                              WHERE world_id = :w ORDER BY type_name, rev DESC""", w=w)
    docs = [to_yaml_doc(r["type_name"], r["parent"], r["body"]) for r in rs]
    rel = await db.scalar(c, "SELECT settings->'relation_types' FROM world WHERE id = :w", w=w) or []
    if rel and docs:
        docs[0]["relation_types"] = relation_types_to_yaml(rel)
    text = yaml.safe_dump_all(docs, allow_unicode=True, sort_keys=False)
    return Response(text, media_type="application/x-yaml; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="schemas.yaml"'})


@router.post("/worlds/{w}/schemas/yaml")
async def upload_yaml(w: uuid.UUID, request: Request, c: AsyncConnection = Depends(conn)):
    """上传 YAML（可含多个文档，用 --- 分隔）。请求体直接是 YAML 文本，或 multipart 的 file 字段。"""
    role = await require_role(c, w, "editor")
    raw = await _read_yaml(request)
    try:
        docs = [d for d in yaml.safe_load_all(raw) if d]
    except yaml.YAMLError as e:
        raise bad_request(f"YAML 解析失败：{e}")
    if not docs:
        raise bad_request("YAML 里没有内容")
    saved, reports, rel_in = [], [], {}
    for d in docs:
        if not isinstance(d, dict) or not d.get("type"):
            raise bad_request("每个文档都需要 type 字段")
        if d.get("relation_types"):
            rel_in.update(d["relation_types"])
    if rel_in and role != "owner":
        raise ApiError(403, "forbidden", "YAML 里含关系类型，只有所有者可以上传")
    for d in docs:
        name = str(d["type"]).strip()
        parent, body = from_yaml_doc(d)
        row = await _save(c, w, name, parent, body)
        saved.append(_out(row))
        reports.append(await check_entities(c, w, name))
    if rel_in:
        cur = await _relation_types(c, w, lock=True)
        by = {r["name"]: r for r in cur}
        for n, spec in rel_in.items():
            by[n] = _rel_from_yaml(n, spec, by.get(n))
        await _store_relation_types(c, w, list(by.values()))
    return {"saved": saved, "reports": reports}


async def _read_yaml(request: Request) -> str:
    ct = request.headers.get("content-type", "")
    if ct.startswith("multipart/"):
        form = await request.form()
        f = form.get("file")
        if f is None or not hasattr(f, "read"):
            raise bad_request("multipart 里需要 file 字段")
        data = await f.read(MAX_YAML + 1)
    else:
        data = await request.body()
    if len(data) > MAX_YAML:
        raise ApiError(413, "too_large", "YAML 文件不能超过 512 KB")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        raise bad_request("YAML 必须是 UTF-8 编码")


@router.get("/worlds/{w}/schemas/{type_name}")
async def get_schema(w: uuid.UUID, type_name: str, rev: int | None = None, c: AsyncConnection = Depends(conn)):
    await world_role(c, w)
    row = await latest(c, w, type_name, rev)
    if not row:
        raise not_found("设定类型")
    return {**_out(row), "fields": await resolve_fields(c, w, type_name)}


@router.get("/worlds/{w}/schemas/{type_name}/revisions")
async def schema_revisions(w: uuid.UUID, type_name: str, c: AsyncConnection = Depends(conn)):
    await world_role(c, w)
    rs = await db.rows(c, "SELECT id, type_name, parent, rev, created_at FROM schema_def WHERE world_id = :w AND type_name = :t ORDER BY rev DESC",
                       w=w, t=type_name)
    if not rs:
        raise not_found("设定类型")
    return rs


@router.put("/worlds/{w}/schemas/{type_name}")
async def update_schema(w: uuid.UUID, type_name: str, body: SchemaPatch, if_match: str | None = Header(None),
                        c: AsyncConnection = Depends(conn)):
    """保存 = 新 rev；If-Match 填读到的 rev（可省略）。返回新定义和对存量实体的校验报告。"""
    await require_role(c, w, "editor")
    cur = await latest(c, w, type_name)
    if not cur:
        raise not_found("设定类型")
    exp = crud.if_match(if_match)
    if exp is not None and exp != cur["rev"]:
        raise crud.conflict(_out(cur))
    parent = body.parent if "parent" in body.model_fields_set else cur["parent"]
    new_body = body.body if body.body is not None else cur["body"]
    row = await _save(c, w, type_name, parent, new_body)
    return {**_out(row), "report": await check_entities(c, w, type_name)}


@router.get("/worlds/{w}/schemas/{type_name}/report")
async def schema_report(w: uuid.UUID, type_name: str, c: AsyncConnection = Depends(conn)):
    await world_role(c, w)
    if not await latest(c, w, type_name):
        raise not_found("设定类型")
    return await check_entities(c, w, type_name)


@router.delete("/worlds/{w}/schemas/{type_name}")
async def delete_schema(w: uuid.UUID, type_name: str, c: AsyncConnection = Depends(conn)):
    await require_role(c, w, "owner")
    if not await latest(c, w, type_name):
        raise not_found("设定类型")
    n = await db.scalar(c, "SELECT count(*) FROM entity WHERE world_id = :w AND type = :t AND deleted_at IS NULL", w=w, t=type_name)
    if n:
        raise ApiError(409, "in_use", f"还有 {n} 个设定使用这个类型，先改类型或删除它们", {"count": n})
    kids = await db.scalar(c, """SELECT count(*) FROM (SELECT DISTINCT ON (type_name) type_name, parent FROM schema_def
                                  WHERE world_id = :w ORDER BY type_name, rev DESC) s WHERE s.parent = :t""", w=w, t=type_name)
    if kids:
        raise ApiError(409, "in_use", f"还有 {kids} 个类型继承它", {"count": kids})
    await db.execute(c, "DELETE FROM schema_def WHERE world_id = :w AND type_name = :t", w=w, t=type_name)
    return {"ok": True}


@router.get("/worlds/{w}/schemas/{type_name}/yaml")
async def download_yaml(w: uuid.UUID, type_name: str, c: AsyncConnection = Depends(conn)):
    await world_role(c, w)
    row = await latest(c, w, type_name)
    if not row:
        raise not_found("设定类型")
    text = yaml.safe_dump(to_yaml_doc(row["type_name"], row["parent"], row["body"]), allow_unicode=True, sort_keys=False)
    return Response(text, media_type="application/x-yaml; charset=utf-8",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{_q(type_name)}.yaml"})


def _q(s: str) -> str:
    from urllib.parse import quote
    return quote(s)


# ---------------- YAML ⇄ body（4.1）----------------
def to_yaml_doc(type_name: str, parent: str | None, body: dict) -> dict:
    d: dict[str, Any] = {"type": type_name}
    if parent:
        d["parent"] = parent
    if body.get("group"):
        d["group"] = body["group"]
    if body.get("display"):
        d["display"] = body["display"]
    fields: dict[str, Any] = {}
    for f in body.get("fields", []):
        spec: dict[str, Any] = {}
        k = f.get("kind", "text")
        if k == "enum":
            spec["enum"] = f.get("options", [])
        elif k == "multi":
            spec["multi"] = f.get("options", [])
        else:
            spec[k] = True
        if f.get("required"):
            spec["required"] = True
        if f.get("indexed"):
            spec["indexed"] = True
        if f.get("default") is not None:
            spec["default"] = f["default"]
        fields[f["name"]] = spec
    d["fields"] = fields
    if body.get("refs"):
        d["refs"] = body["refs"]
    return d


def from_yaml_doc(d: dict) -> tuple[str | None, dict]:
    fields_in = d.get("fields") or {}
    fields: list[dict] = []
    if isinstance(fields_in, list):         # 已经是列表形式（本系统导出的 JSON 风格）
        fields = fields_in
    elif isinstance(fields_in, dict):
        for name, spec in fields_in.items():
            spec = spec or {}
            if not isinstance(spec, dict):
                raise bad_request(f"字段 {name} 的定义必须是映射")
            kind, options = "text", []
            if "enum" in spec:
                kind, options = "enum", spec["enum"] or []
            elif "multi" in spec:
                kind, options = "multi", spec["multi"] or []
            else:
                for k in ("longtext", "text", "number", "bool", "ref"):
                    if k in spec:
                        kind = k
                        break
                else:
                    if spec.get("kind") in KINDS:
                        kind, options = spec["kind"], spec.get("options") or []
            if "long" in spec and spec["long"] and kind == "text":
                kind = "longtext"
            fields.append({"name": str(name), "kind": kind, "options": options, "required": spec.get("required", False),
                           "indexed": spec.get("indexed", False), "default": spec.get("default")})
    else:
        raise bad_request("fields 必须是映射或列表")
    body = {"group": d.get("group"), "display": d.get("display") or {}, "fields": fields, "refs": d.get("refs") or {}}
    return d.get("parent"), body


def relation_types_to_yaml(rel: list[dict]) -> dict:
    return {r["name"]: {"from": r.get("src_types", []), "to": r.get("dst_types", []), "symmetric": bool(r.get("symmetric")),
                        "temporal": bool(r.get("temporal")), "exclusive": bool(r.get("exclusive")), "color": r.get("color")}
            for r in rel}


def _rel_from_yaml(name: str, spec: dict | None, old: dict | None) -> dict:
    spec = spec or {}
    base = dict(old or {"name": name, "symmetric": False, "temporal": False, "exclusive": False, "src_types": [], "dst_types": [], "color": "#888888"})
    base.update({"name": name, "src_types": list(spec.get("from", base["src_types"])), "dst_types": list(spec.get("to", base["dst_types"]))})
    for k in ("symmetric", "temporal", "exclusive"):
        if k in spec:
            base[k] = bool(spec[k])
    if spec.get("color"):
        base["color"] = spec["color"]
    return base


# ---------------- 关系类型（world.settings.relation_types）----------------
class RelType(BaseModel):
    name: str = Field(min_length=1, max_length=30)
    symmetric: bool = False
    temporal: bool = False
    exclusive: bool = False
    src_types: list[str] = []
    dst_types: list[str] = []
    color: str = "#888888"


async def _relation_types(c: AsyncConnection, w: uuid.UUID, lock: bool = False) -> list[dict]:
    s = await db.scalar(c, f"SELECT settings FROM world WHERE id = :w {'FOR UPDATE' if lock else ''}", w=w) or {}
    return list(s.get("relation_types") or [])


async def _store_relation_types(c: AsyncConnection, w: uuid.UUID, items: list[dict]) -> None:
    n = await db.execute(c, """UPDATE world SET settings = jsonb_set(settings, '{relation_types}', CAST(:r AS jsonb), true)
                                WHERE id = :w""", r=items, w=w)
    if not n:
        raise ApiError(403, "forbidden", "只有所有者可以修改关系类型")


async def relation_type_meta(c: AsyncConnection, w: uuid.UUID) -> dict[str, dict]:
    """关系类型元数据（名称 → 定义）。relations.py 校验时使用。"""
    return {r["name"]: r for r in await _relation_types(c, w)}


@router.get("/worlds/{w}/relation-types")
async def get_relation_types(w: uuid.UUID, c: AsyncConnection = Depends(conn)):
    await world_role(c, w)
    rel = await _relation_types(c, w)
    counts = {r["type"]: r["n"] for r in await db.rows(
        c, "SELECT type, count(*) AS n FROM relation WHERE world_id = :w AND deleted_at IS NULL GROUP BY type", w=w)}
    return [{**r, "n_relations": counts.get(r["name"], 0)} for r in rel]


@router.put("/worlds/{w}/relation-types")
async def put_relation_types(w: uuid.UUID, body: list[RelType], c: AsyncConnection = Depends(conn)):
    await require_role(c, w, "owner")
    names = [r.name for r in body]
    if len(set(names)) != len(names):
        raise bad_request("关系类型名称重复")
    cur = await _relation_types(c, w, lock=True)
    removed = {r["name"] for r in cur} - set(names)
    if removed:
        used = await db.rows(c, "SELECT DISTINCT type FROM relation WHERE world_id = :w AND deleted_at IS NULL AND type = ANY(CAST(:t AS text[]))",
                             w=w, t=crud.pg_array(sorted(removed)))
        if used:
            raise ApiError(409, "in_use", "这些关系类型还有关系在使用：" + "、".join(u["type"] for u in used),
                           {"types": [u["type"] for u in used]})
    items = [r.model_dump() for r in body]
    await _store_relation_types(c, w, items)
    return items
