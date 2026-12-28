"""把一条 AI 建议应用到库（DEVPLAN 第 4 节、18.4）。

- 调用方负责事务和 `app.user_id`（业务连接）；自动同步时还要先 `set_config('app.batch_id', …)`，history 才会记批次。
- 乐观锁（R26）：`base_versions` 里列出的对象，当前版本不一致就抛 409（人工采纳）；自动模式下由调用方捕获后降级为待审核。
- 实体写入后的 `search_tsv / dict_rev`：由领域同事的 `app/services/textindex.py` 负责。该模块存在且提供
  `reindex_entity(c, world_id, entity_id)`（或 index_entity / update_entity_index）时调用；否则只写基础字段（shortcut: 模块落地后无需改本文件）。
"""
from __future__ import annotations

import inspect
import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncConnection

from .. import crud, db
from ..errors import ApiError, bad_request, conflict

# 18.4 白名单；其余一律人工
AUTO_KINDS = {"set_state", "new_relation", "new_event", "map_stop", "new_entity", "summary"}
KIND_SCOPE = {"set_state": "state", "new_relation": "relation", "map_stop": "map", "new_event": "event", "new_entity": "entity"}
ALL_KINDS = {"new_entity", "set_attr", "set_state", "new_relation", "end_relation", "delete_relation", "new_event", "map_stop",
             "destroy", "merge", "rename", "summary", "warning"}
ALWAYS_REVIEW = {"end_relation", "delete_relation", "merge", "rename", "destroy"}
BV_TABLES = {"entity": "entity", "relation": "relation", "map_feature": "map_feature", "chapter": "chapter", "event": "event"}


def _arr(p: str) -> str:
    """jsonb 数组 → text[]（db 层把 list 转成 JSON 字符串）。"""
    return f"ARRAY(SELECT jsonb_array_elements_text(CAST(:{p} AS jsonb)))"


def _uid(v: Any, what: str = "id") -> uuid.UUID:
    try:
        return uuid.UUID(str(v))
    except (ValueError, TypeError):
        raise bad_request(f"{what} 不是合法的 UUID") from None


def _is_false(v: Any) -> bool:
    return v is False or (isinstance(v, str) and v.strip().lower() in ("false", "否", "死亡", "已死亡", "身死"))


def realm_index(order: list[str], value: Any) -> int | None:
    if not isinstance(value, str):
        return None
    for i, name in enumerate(order):
        if name and name in value:
            return i
    return None


def high_risk(kind: str, target: dict, world_settings: dict | None) -> bool:
    """DEVPLAN 第 4 节：死亡、损毁、跌境、删除或结束关系、合并、改名永远人工审核。"""
    if kind in ALWAYS_REVIEW:
        return True
    if kind in ("set_state", "set_attr"):
        attrs = target.get("attrs") or {}
        if "存活" in attrs and _is_false(attrs["存活"]):
            return True
        if "损毁" in str(attrs.get("状态", "")):
            return True
        order = list((world_settings or {}).get("realm_order") or [])
        new_i = realm_index(order, attrs.get("境界"))
        old_i = realm_index(order, (target.get("before") or {}).get("境界"))
        if new_i is not None and old_i is not None and new_i < old_i:
            return True
    return False


def auto_allowed(kind: str, target: dict, confidence: float | None, settings: dict) -> bool:
    """自动模式的静态检查（白名单、范围、高风险、置信度）；版本、角色在写入时另查。"""
    sync = (settings or {}).get("sync") or {}
    if kind not in AUTO_KINDS or high_risk(kind, target, settings):
        return False
    if "kinds" in sync and kind not in set(sync["kinds"] or []):
        return False
    scope = sync.get("scope")
    if scope is not None and kind in KIND_SCOPE and KIND_SCOPE[kind] not in set(scope):
        return False
    threshold = float(sync.get("threshold", 0.8))
    return confidence is not None and confidence >= threshold


async def reindex_entity(c: AsyncConnection, world: uuid.UUID, entity_id: uuid.UUID) -> bool:
    try:
        from . import textindex  # type: ignore[attr-defined]
    except ImportError:
        return False
    for name in ("reindex_entity", "index_entity", "update_entity_index"):
        fn = getattr(textindex, name, None)
        if fn:
            r = fn(c, world, entity_id)
            if inspect.isawaitable(r):
                await r
            return True
    return False


async def _check_base_versions(c: AsyncConnection, world: uuid.UUID, bv: dict) -> None:
    for key, expect in (bv or {}).items():
        typ, _, oid = str(key).partition(":")
        table = BV_TABLES.get(typ)
        if not table or not oid:
            raise bad_request(f"base_versions 键不合法：{key}")
        cur = await db.scalar(c, f"SELECT version FROM {table} WHERE world_id = :w AND id = :id AND deleted_at IS NULL",
                              w=world, id=_uid(oid))
        if cur is None:
            raise ApiError(409, "target_gone", "目标对象已不存在", {"key": key})
        if int(cur) != int(expect):
            raise conflict({"key": key, "current": cur, "expected": expect})


async def _need(c: AsyncConnection, table: str, world: uuid.UUID, id_: Any, what: str) -> uuid.UUID:
    i = _uid(id_, what)
    ok = await db.scalar(c, f"SELECT 1 FROM {table} WHERE world_id = :w AND id = :id AND deleted_at IS NULL", w=world, id=i)
    if not ok:
        raise ApiError(409, "target_gone", f"{what}不存在或不在本世界", {"id": str(i)})
    return i


def _scalar_attrs(attrs: Any) -> dict:
    attrs = attrs or {}
    if not isinstance(attrs, dict) or any(isinstance(v, (dict, list)) for v in attrs.values()):
        raise bad_request("attrs 只能放标量")
    return attrs


async def apply_suggestion(c: AsyncConnection, world: uuid.UUID, sug: dict, user_id: uuid.UUID) -> dict:
    """应用一条建议。warning 不写库。返回 {changed: [...]} 供界面展示。"""
    kind, t = sug["kind"], dict(sug["target"] or {})
    if kind == "warning":
        return {"changed": []}
    await _check_base_versions(c, world, sug.get("base_versions") or {})
    fn = _HANDLERS.get(kind)
    if not fn:
        raise bad_request(f"未知的建议类型：{kind}")
    return await fn(c, world, t, sug)


async def _new_entity(c, w, t, sug):
    attrs = _scalar_attrs(t.get("attrs"))
    name = (t.get("name") or "").strip()
    if not name or not t.get("type"):
        raise bad_request("new_entity 需要 type 和 name")
    if not await db.scalar(c, "SELECT 1 FROM schema_def WHERE world_id = :w AND type_name = :t", w=w, t=t["type"]):
        raise bad_request(f"世界里没有「{t['type']}」这个设定类型")
    tags = list(dict.fromkeys(list(t.get("tags") or []) + ["AI 新建"]))
    eid = uuid.uuid4()
    await db.execute(c, f"""INSERT INTO entity (id, world_id, type, name, aliases, summary, attrs, tags)
                            VALUES (:id, :w, :type, :name, {_arr('aliases')}, :summary, CAST(:attrs AS jsonb), {_arr('tags')})""",
                     id=eid, w=w, type=t["type"], name=name, aliases=list(t.get("aliases") or []),
                     summary=t.get("summary"), attrs=attrs, tags=tags)
    ch = (sug.get("evidence") or {}).get("chapter_id")
    if ch:   # 登记出场，防剧透召回（18.7）依赖它
        await db.execute(c, """INSERT INTO appearance (world_id, entity_id, book_id, chapters)
                               SELECT :w, :e, book_id, int4range(no, no + 1) FROM chapter WHERE id = :c AND world_id = :w
                               ON CONFLICT DO NOTHING""", w=w, e=eid, c=_uid(ch))
    await reindex_entity(c, w, eid)
    return {"changed": [{"tbl": "entity", "id": str(eid)}]}


async def _set_attr(c, w, t, sug):
    eid = await _need(c, "entity", w, t.get("entity_id"), "实体")
    attrs = _scalar_attrs(t.get("attrs"))
    await db.execute(c, "UPDATE entity SET attrs = attrs || CAST(:a AS jsonb) WHERE id = :id AND world_id = :w", a=attrs, id=eid, w=w)
    await reindex_entity(c, w, eid)
    return {"changed": [{"tbl": "entity", "id": str(eid)}]}


async def _set_state(c, w, t, sug, extra: dict | None = None):
    eid = await _need(c, "entity", w, t.get("entity_id"), "实体")
    cid = await _need(c, "chapter", w, t.get("chapter_id"), "章节")
    attrs = {**_scalar_attrs(t.get("attrs")), **(extra or {})}
    await db.execute(c, """INSERT INTO entity_state (world_id, entity_id, chapter_id, attrs)
                           VALUES (:w, :e, :c, CAST(:a AS jsonb))
                           ON CONFLICT (entity_id, chapter_id) DO UPDATE
                              SET attrs = CASE WHEN entity_state.deleted_at IS NULL THEN entity_state.attrs || EXCLUDED.attrs
                                               ELSE EXCLUDED.attrs END, deleted_at = NULL""", w=w, e=eid, c=cid, a=attrs)
    return {"changed": [{"tbl": "entity_state", "id": f"{eid}|{cid}"}]}


async def _destroy(c, w, t, sug):
    return await _set_state(c, w, t, sug, {"状态": "损毁"})


def _range(v):
    return crud.range_text(v)


async def _new_relation(c, w, t, sug):
    src = await _need(c, "entity", w, t.get("src"), "起点实体")
    dst = await _need(c, "entity", w, t.get("dst"), "终点实体")
    typ = t.get("type")
    if not typ:
        raise bad_request("new_relation 需要 type")
    known = await db.scalar(c, "SELECT settings->'relation_types' FROM world WHERE id = :w", w=w) or []
    if known and typ not in {r.get("name") for r in known}:
        raise bad_request(f"未知的关系类型：{typ}")
    book = t.get("book_id")
    if book:
        book = await _need(c, "book", w, book, "书")
    chapters, years = _range(t.get("chapters")), _range(t.get("years"))
    dup = await db.scalar(c, """SELECT id FROM relation WHERE world_id = :w AND src = :s AND dst = :d AND type = :t AND deleted_at IS NULL
                                  AND book_id IS NOT DISTINCT FROM :b
                                  AND (CAST(:ch AS int4range) IS NULL OR chapters IS NULL OR chapters && CAST(:ch AS int4range))
                                LIMIT 1""", w=w, s=src, d=dst, t=typ, b=book, ch=chapters)
    if dup:
        return {"changed": [], "noop": True, "relation_id": str(dup)}
    rid = uuid.uuid4()
    await db.execute(c, """INSERT INTO relation (id, world_id, book_id, src, dst, type, chapters, years, attrs)
                           VALUES (:id, :w, :b, :s, :d, :t, CAST(:ch AS int4range), CAST(:y AS int4range), CAST(:a AS jsonb))""",
                     id=rid, w=w, b=book, s=src, d=dst, t=typ, ch=chapters, y=years, a=_scalar_attrs(t.get("attrs")))
    return {"changed": [{"tbl": "relation", "id": str(rid)}]}


async def _end_relation(c, w, t, sug):
    rid = await _need(c, "relation", w, t.get("relation_id"), "关系")
    end = t.get("end_chapter")
    if not isinstance(end, int):
        raise bad_request("end_relation 需要整数 end_chapter")
    n = await db.execute(c, """UPDATE relation SET chapters = int4range(lower(chapters), :e, '[)')
                                WHERE id = :id AND world_id = :w AND book_id IS NOT NULL
                                  AND (lower(chapters) IS NULL OR lower(chapters) < :e)""", id=rid, w=w, e=end)
    if not n:
        raise ApiError(409, "invalid_state", "这条关系不是书内关系，或结束章不在起始章之后")
    return {"changed": [{"tbl": "relation", "id": str(rid)}]}


async def _delete_relation(c, w, t, sug):
    rid = await _need(c, "relation", w, t.get("relation_id"), "关系")
    await db.execute(c, "UPDATE relation SET deleted_at = now() WHERE id = :id AND world_id = :w", id=rid, w=w)
    return {"changed": [{"tbl": "relation", "id": str(rid)}]}


async def _new_event(c, w, t, sug):
    cid = await _need(c, "chapter", w, t.get("chapter_id"), "章节")
    title = (t.get("title") or "").strip()
    if not title:
        raise bad_request("new_event 需要 title")
    loc = await _need(c, "entity", w, t["location_id"], "地点") if t.get("location_id") else None
    eid = uuid.uuid4()
    await db.execute(c, "INSERT INTO event (id, world_id, chapter_id, title, seq, location_id) VALUES (:id, :w, :c, :t, :s, :l)",
                     id=eid, w=w, c=cid, t=title, s=int(t.get("seq") or 0), l=loc)
    changed = [{"tbl": "event", "id": str(eid)}]
    for r in t.get("roles") or []:
        ent = await _need(c, "entity", w, r.get("entity_id"), "参与实体")
        await db.execute(c, """INSERT INTO event_role (world_id, event_id, entity_id, role) VALUES (:w, :ev, :en, :r)
                               ON CONFLICT (event_id, entity_id, role) DO UPDATE SET deleted_at = NULL""",
                         w=w, ev=eid, en=ent, r=str(r.get("role") or "参与"))
        changed.append({"tbl": "event_role", "id": f"{eid}|{ent}|{r.get('role') or '参与'}"})
    return {"changed": changed}


def _xy(coords: Any) -> list | None:
    if isinstance(coords, list) and len(coords) >= 2 and all(isinstance(v, (int, float)) for v in coords[:2]):
        return [coords[0], coords[1]]
    if isinstance(coords, list) and coords and isinstance(coords[0], list):
        return _xy(coords[0])
    return None


async def _map_stop(c, w, t, sug):
    layer = await _need(c, "map_layer", w, t.get("layer_id"), "地图图层")
    traveler = await _need(c, "entity", w, t.get("traveler_id"), "人物")
    place = await _need(c, "entity", w, t.get("place_id"), "地点")
    no = t.get("chapter_no")
    if not isinstance(no, int):
        raise bad_request("map_stop 需要整数 chapter_no")
    book = await _need(c, "book", w, t["book_id"], "书") if t.get("book_id") else None
    pt = await db.scalar(c, """SELECT coords FROM map_feature WHERE world_id = :w AND layer_id = :l AND entity_id = :p
                               AND kind = 'point' AND deleted_at IS NULL LIMIT 1""", w=w, l=layer, p=place)
    xy = _xy(pt)
    if not xy:
        raise ApiError(409, "invalid_state", "这个地点没有在该图层上标注")
    line = await db.one(c, """SELECT id, coords, chapters FROM map_feature WHERE world_id = :w AND layer_id = :l AND entity_id = :t
                              AND kind = 'polyline' AND book_id IS NOT DISTINCT FROM :b AND deleted_at IS NULL
                              ORDER BY id LIMIT 1""", w=w, l=layer, t=traveler, b=book)
    if line:
        coords = list(line["coords"] or [])
        if not coords or coords[-1] != xy:
            coords.append(xy)
        ch = line["chapters"]
        lo = min(ch.lower, no) if ch is not None and not ch.isempty and ch.lower is not None else no
        hi = max(ch.upper, no + 1) if ch is not None and not ch.isempty and ch.upper is not None else no + 1
        await db.execute(c, "UPDATE map_feature SET coords = CAST(:c AS jsonb), chapters = int4range(:lo, :hi) WHERE id = :id",
                         c=coords, lo=lo, hi=hi, id=line["id"])
        fid = line["id"]
    else:
        fid = uuid.uuid4()
        await db.execute(c, """INSERT INTO map_feature (id, world_id, layer_id, entity_id, kind, coords, chapters, book_id)
                               VALUES (:id, :w, :l, :t, 'polyline', CAST(:c AS jsonb), int4range(:lo, :hi), :b)""",
                         id=fid, w=w, l=layer, t=traveler, c=[xy], lo=no, hi=no + 1, b=book)
    return {"changed": [{"tbl": "map_feature", "id": str(fid)}]}


async def _repoint(c, table: str, col: str, pk: list[str], w, keep, drop) -> None:
    """把 drop 的行改指向 keep；主键冲突（keep 已有同样的行）就把 drop 的行软删除。"""
    rows = await db.rows(c, f"SELECT {', '.join(pk)} FROM {table} WHERE world_id = :w AND {col} = :d AND deleted_at IS NULL", w=w, d=drop)
    for r in rows:
        cond = " AND ".join(f"{k} = :k_{k}" for k in pk)
        params = {f"k_{k}": r[k] for k in pk}
        sp = await c.begin_nested()
        try:
            await db.execute(c, f"UPDATE {table} SET {col} = :keep WHERE {cond}", keep=keep, **params)
            await sp.commit()
        except Exception:  # noqa: BLE001  主键或排他约束冲突：丢弃 drop 的这一行（单主键表不兜底，直接报错）
            await sp.rollback()
            if table not in ("appearance", "entity_state", "event_role", "foreshadow_entity", "relation"):
                raise
            await db.execute(c, f"UPDATE {table} SET deleted_at = now() WHERE {cond}", **params)


async def _merge(c, w, t, sug):
    keep = await _need(c, "entity", w, t.get("keep_id"), "保留的实体")
    drop = await _need(c, "entity", w, t.get("drop_id"), "被合并的实体")
    if keep == drop:
        raise bad_request("不能把实体合并到自己")
    await db.execute(c, """UPDATE entity k SET aliases = ARRAY(SELECT DISTINCT a FROM unnest(k.aliases || d.aliases || ARRAY[d.name]) a WHERE a <> k.name)
                             FROM entity d WHERE k.id = :k AND d.id = :d""", k=keep, d=drop)
    # 两者之间的关系先软删，避免改指向后出现自环
    await db.execute(c, """UPDATE relation SET deleted_at = now() WHERE world_id = :w AND deleted_at IS NULL
                             AND ((src = :k AND dst = :d) OR (src = :d AND dst = :k))""", w=w, k=keep, d=drop)
    await _repoint(c, "relation", "src", ["id"], w, keep, drop)
    await _repoint(c, "relation", "dst", ["id"], w, keep, drop)
    await _repoint(c, "appearance", "entity_id", ["entity_id", "book_id", "chapters"], w, keep, drop)
    await _repoint(c, "entity_state", "entity_id", ["entity_id", "chapter_id"], w, keep, drop)
    await _repoint(c, "event_role", "entity_id", ["event_id", "entity_id", "role"], w, keep, drop)
    await _repoint(c, "foreshadow_entity", "entity_id", ["foreshadow_id", "entity_id"], w, keep, drop)
    await _repoint(c, "event", "location_id", ["id"], w, keep, drop)
    await _repoint(c, "chapter", "pov_entity", ["id"], w, keep, drop)
    await _repoint(c, "map_feature", "entity_id", ["id"], w, keep, drop)
    await db.execute(c, "UPDATE entity SET deleted_at = now() WHERE id = :d AND world_id = :w", d=drop, w=w)
    await reindex_entity(c, w, keep)
    return {"changed": [{"tbl": "entity", "id": str(keep)}, {"tbl": "entity", "id": str(drop)}]}


async def _rename(c, w, t, sug):
    eid = await _need(c, "entity", w, t.get("entity_id"), "实体")
    name = (t.get("name") or "").strip()
    if not name:
        raise bad_request("rename 需要 name")
    await db.execute(c, f"UPDATE entity SET name = :n, aliases = {_arr('al')} WHERE id = :id AND world_id = :w",
                     n=name, al=list(t.get("aliases") or []), id=eid, w=w)
    await reindex_entity(c, w, eid)
    return {"changed": [{"tbl": "entity", "id": str(eid)}]}


async def _summary(c, w, t, sug):
    import base64
    cid = await _need(c, "chapter", w, t.get("chapter_id"), "章节")
    try:
        blob = base64.b64decode(t["nonce"]) + base64.b64decode(t["cipher"])   # crypto.md：summary_cipher = nonce ‖ ct
    except (KeyError, ValueError, TypeError):
        raise bad_request("summary 需要 base64 的 cipher 和 nonce") from None
    kv = t.get("key_version")
    cur = await db.scalar(c, "SELECT key_version FROM chapter WHERE id = :id", id=cid)
    if cur is not None and kv is not None and int(kv) != int(cur):
        raise ApiError(409, "key_version", "摘要密文的密钥版本与章节不一致", {"expected": cur})
    await db.execute(c, "UPDATE chapter SET summary_cipher = :b WHERE id = :id AND world_id = :w", b=blob, id=cid, w=w)
    return {"changed": [{"tbl": "chapter", "id": str(cid)}]}


_HANDLERS = {"new_entity": _new_entity, "set_attr": _set_attr, "set_state": _set_state, "new_relation": _new_relation,
             "end_relation": _end_relation, "delete_relation": _delete_relation, "new_event": _new_event, "map_stop": _map_stop,
             "destroy": _destroy, "merge": _merge, "rename": _rename, "summary": _summary}
