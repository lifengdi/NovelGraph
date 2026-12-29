"""图谱与时间切片：邻居、最短路径、全图概览、中心度、世界快照、对比、时间线（3.5、5.4、18.7）。"""
from __future__ import annotations

import time
import uuid
from typing import Any, Literal

import networkx as nx
from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncConnection

from .. import crud, db
from ..config import get_settings
from ..deps import conn, require_role
from ..errors import bad_request, not_found
from ..services.narrative import load_order

router = APIRouter(tags=["graph"])

CLUSTER_THRESHOLD = 1500          # 超过这个节点数，overview 按社区聚合
CACHE_TTL = 600.0                 # 10 分钟
_cache: dict[tuple, tuple[float, Any]] = {}

# 时间切片（3.5）：书内关系 chapters 为空 = 全书有效；全局关系没填世界历时不按年份过滤
# 不给书 = 所有书；不给章 = 全书（不切片）。与 graph_neighbors()（迁移 011）一致。
SLICE = """((r.book_id IS NOT NULL AND (CAST(:book AS uuid) IS NULL OR r.book_id = CAST(:book AS uuid))
           AND (CAST(:n AS int) IS NULL OR r.chapters IS NULL OR r.chapters @> CAST(:n AS int)))
         OR (r.book_id IS NULL AND (r.years IS NULL OR CAST(:year AS int) IS NULL OR r.years @> CAST(:year AS int))))"""


def _cached(key: tuple):
    hit = _cache.get(key)
    if hit and time.monotonic() - hit[0] < CACHE_TTL:
        return hit[1]
    return None


def _store(key: tuple, val: Any) -> Any:
    if len(_cache) > 200:
        _cache.clear()
    _cache[key] = (time.monotonic(), val)
    return val


def clear_cache() -> None:
    _cache.clear()


async def _year_of(c: AsyncConnection, w: uuid.UUID, book: uuid.UUID | None, no: int | None) -> int | None:
    if book is None or no is None:
        return None
    return await db.scalar(c, "SELECT world_year FROM chapter WHERE world_id = :w AND book_id = :b AND no = :n AND deleted_at IS NULL",
                           w=w, b=book, n=no)


async def _sym_types(c: AsyncConnection, w: uuid.UUID) -> list[str]:
    s = await db.scalar(c, "SELECT settings FROM world WHERE id = :w", w=w) or {}
    return [t["name"] for t in s.get("relation_types", []) if t.get("symmetric")]


async def _colors(c: AsyncConnection, w: uuid.UUID) -> dict[str, str]:
    rs = await db.rows(c, """SELECT DISTINCT ON (type_name) type_name, body->'display'->>'color' AS color
                               FROM schema_def WHERE world_id = :w ORDER BY type_name, rev DESC""", w=w)
    return {r["type_name"]: r["color"] or "#888888" for r in rs}


def _node(r: dict, colors: dict[str, str]) -> dict:
    return {"id": r["id"], "type": r["type"], "name": r["name"], "color": colors.get(r["type"], "#888888"),
            **({"depth": r["depth"]} if "depth" in r else {})}


async def _edges_among(c: AsyncConnection, w: uuid.UUID, ids: list[uuid.UUID], book, n, year) -> list[dict]:
    if not ids:
        return []
    rs = await db.rows(c, f"""SELECT r.id, r.src, r.dst, r.type, r.book_id, r.chapters, r.years, r.attrs
                                FROM relation r
                               WHERE r.world_id = :w AND r.deleted_at IS NULL
                                 AND r.src IN (SELECT CAST(x AS uuid) FROM jsonb_array_elements_text(CAST(:ids AS jsonb)) x)
                                 AND r.dst IN (SELECT CAST(x AS uuid) FROM jsonb_array_elements_text(CAST(:ids AS jsonb)) x)
                                 AND {SLICE}
                               ORDER BY r.id""", w=w, ids=[str(i) for i in ids], book=book, n=n, year=year)
    return [crud.norm(r) for r in rs]


# ---------------- 邻居 ----------------
class NeighborsIn(BaseModel):
    start: uuid.UUID
    depth: int = Field(1, ge=1, le=3)
    direction: Literal["out", "in", "both"] = "both"
    types: list[str] | None = None
    book: uuid.UUID | None = None
    chapter_no: int | None = None
    world_year: int | None = None      # 不给时由 (book, chapter_no) 推出
    max_nodes: int = Field(500, ge=1)


async def neighbors_subgraph(c: AsyncConnection, w: uuid.UUID, start: uuid.UUID, depth: int, direction: str,
                             types: list[str] | None, book, n, year, max_nodes: int) -> dict:
    max_nodes = min(max_nodes, get_settings().graph_max_nodes)
    rows = await db.rows(c, """
        SELECT g.node, g.depth, g.truncated FROM graph_neighbors(:w, :s, :d, :book, :n, :year,
             CASE WHEN CAST(:types AS jsonb) IS NULL THEN NULL ELSE ARRAY(SELECT jsonb_array_elements_text(CAST(:types AS jsonb))) END,
             ARRAY(SELECT jsonb_array_elements_text(CAST(:sym AS jsonb))), :dir, :mx, 200) g""",
        w=w, s=start, d=depth, book=book, n=n, year=year, types=types, sym=await _sym_types(c, w), dir=direction, mx=max_nodes)
    if not rows:
        raise not_found("起点实体")
    depths = {r["node"]: r["depth"] for r in rows}
    truncated = any(r["truncated"] for r in rows)
    ents = await db.rows(c, """SELECT id, type, name FROM entity WHERE world_id = :w AND deleted_at IS NULL
                                 AND id IN (SELECT CAST(x AS uuid) FROM jsonb_array_elements_text(CAST(:ids AS jsonb)) x)""",
                         w=w, ids=[str(i) for i in depths])
    if start not in {e["id"] for e in ents}:
        raise not_found("起点实体")
    colors = await _colors(c, w)
    nodes = [_node({**e, "depth": depths[e["id"]]}, colors) for e in ents]
    edges = await _edges_among(c, w, [e["id"] for e in ents], book, n, year)
    return {"nodes": nodes, "edges": edges, "truncated": truncated}


@router.post("/worlds/{w}/graph/neighbors")
async def neighbors(w: uuid.UUID, body: NeighborsIn, c: AsyncConnection = Depends(conn)):
    await require_role(c, w, "viewer")
    year = body.world_year if body.world_year is not None else await _year_of(c, w, body.book, body.chapter_no)
    return await neighbors_subgraph(c, w, body.start, body.depth, body.direction, body.types, body.book, body.chapter_no,
                                    year, body.max_nodes)


# ---------------- 最短路径 ----------------
class PathIn(BaseModel):
    src: uuid.UUID
    dst: uuid.UUID
    book: uuid.UUID | None = None
    chapter_no: int | None = None
    world_year: int | None = None
    types: list[str] | None = None


@router.post("/worlds/{w}/graph/path")
async def shortest_path(w: uuid.UUID, body: PathIn, c: AsyncConnection = Depends(conn)):
    """先取起点 3 跳以内的子图，再交给 networkx 算最短路径（关系当作无向边）。"""
    await require_role(c, w, "viewer")
    year = body.world_year if body.world_year is not None else await _year_of(c, w, body.book, body.chapter_no)
    sub = await neighbors_subgraph(c, w, body.src, 3, "both", body.types, body.book, body.chapter_no, year,
                                   get_settings().graph_max_nodes)
    g = nx.Graph()
    g.add_nodes_from(n["id"] for n in sub["nodes"])
    edge_of: dict[frozenset, dict] = {}
    for e in sub["edges"]:
        g.add_edge(e["src"], e["dst"])
        edge_of.setdefault(frozenset((e["src"], e["dst"])), e)
    if body.dst not in g:
        return {"found": False, "nodes": [], "edges": [], "truncated": sub["truncated"]}
    ids = nx.shortest_path(g, body.src, body.dst)
    by_id = {n["id"]: n for n in sub["nodes"]}
    return {"found": True, "length": len(ids) - 1, "nodes": [by_id[i] for i in ids],
            "edges": [edge_of[frozenset(p)] for p in zip(ids, ids[1:])], "truncated": sub["truncated"]}


# ---------------- 全图 / 中心度 ----------------
async def _load_graph(c: AsyncConnection, w: uuid.UUID, book, n, year) -> tuple[list[dict], list[dict]]:
    ents = await db.rows(c, "SELECT id, type, name FROM entity WHERE world_id = :w AND deleted_at IS NULL ORDER BY id", w=w)
    if book is None:
        q = """SELECT r.id, r.src, r.dst, r.type, r.book_id, r.chapters, r.years, r.attrs FROM relation r
                WHERE r.world_id = :w AND r.deleted_at IS NULL ORDER BY r.id"""
        rels = await db.rows(c, q, w=w)
    else:
        rels = await db.rows(c, f"""SELECT r.id, r.src, r.dst, r.type, r.book_id, r.chapters, r.years, r.attrs FROM relation r
                                     WHERE r.world_id = :w AND r.deleted_at IS NULL AND {SLICE} ORDER BY r.id""",
                             w=w, book=book, n=n, year=year)
    return ents, [crud.norm(r) for r in rels]


@router.get("/worlds/{w}/graph/overview")
async def overview(w: uuid.UUID, book: uuid.UUID | None = None, chapter: int | None = None, n: int | None = None,
                   c: AsyncConnection = Depends(conn)):
    await require_role(c, w, "viewer")
    no = chapter if chapter is not None else n
    key = ("overview", w, book, no)
    if (hit := _cached(key)) is not None:
        return hit
    year = await _year_of(c, w, book, no)
    ents, rels = await _load_graph(c, w, book, no, year)
    colors = await _colors(c, w)
    if len(ents) <= CLUSTER_THRESHOLD:
        return _store(key, {"clustered": False, "truncated": False, "nodes": [_node(e, colors) for e in ents], "edges": rels})
    g = nx.Graph()
    g.add_nodes_from(e["id"] for e in ents)
    g.add_edges_from((r["src"], r["dst"]) for r in rels)
    comms = nx.community.louvain_communities(g, seed=42)
    comms = sorted((sorted(cm, key=str) for cm in comms), key=lambda cm: (-len(cm), str(cm[0])))
    by_id = {e["id"]: e for e in ents}
    member_of, nodes = {}, []
    for i, cm in enumerate(comms):
        cid = f"cluster:{i}"
        top = max(cm, key=lambda x: (g.degree(x), str(x)))
        for x in cm:
            member_of[x] = cid
        nodes.append({"id": cid, "type": "cluster", "name": f"{by_id[top]['name']} 等 {len(cm)} 个", "color": "#999999",
                      "size": len(cm), "members": [str(x) for x in cm[:50]]})
    agg: dict[tuple, int] = {}
    for r in rels:
        a, b = member_of[r["src"]], member_of[r["dst"]]
        if a != b:
            k = tuple(sorted((a, b)))
            agg[k] = agg.get(k, 0) + 1
    edges = [{"id": f"{a}|{b}", "src": a, "dst": b, "type": "cluster", "count": cnt} for (a, b), cnt in sorted(agg.items())]
    return _store(key, {"clustered": True, "truncated": False, "nodes": nodes, "edges": edges})


@router.get("/worlds/{w}/graph/centrality")
async def centrality(w: uuid.UUID, book: uuid.UUID | None = None, chapter: int | None = None,
                     limit: int = Query(50, ge=1, le=500), c: AsyncConnection = Depends(conn)):
    await require_role(c, w, "viewer")
    key = ("centrality", w, book, chapter, limit)
    if (hit := _cached(key)) is not None:
        return hit
    year = await _year_of(c, w, book, chapter)
    ents, rels = await _load_graph(c, w, book, chapter, year)
    g = nx.Graph()
    g.add_nodes_from(e["id"] for e in ents)
    g.add_edges_from((r["src"], r["dst"]) for r in rels)
    deg = nx.degree_centrality(g) if len(g) > 1 else {x: 0.0 for x in g}
    # shortcut: 超过 2000 个节点时介数中心度按 200 个起点抽样近似；需要精确值时改成后台任务
    btw = nx.betweenness_centrality(g, k=200 if len(g) > 2000 else None, seed=42) if len(g) else {}
    rows = [{"id": e["id"], "type": e["type"], "name": e["name"], "degree": g.degree(e["id"]),
             "degree_centrality": round(deg.get(e["id"], 0.0), 6), "betweenness": round(btw.get(e["id"], 0.0), 6)} for e in ents]
    rows.sort(key=lambda r: (-r["betweenness"], -r["degree"], str(r["id"])))
    return _store(key, {"nodes": rows[:limit], "total": len(rows)})


# ---------------- 快照 / 对比 / 时间线 ----------------
async def _point(c: AsyncConnection, w: uuid.UUID, book: uuid.UUID, chapter: int):
    order = await load_order(c, w)
    ch = order.by_pos.get((book, chapter))
    if not ch:
        raise not_found("章节")
    return order, ch


async def _states_until(c: AsyncConnection, w: uuid.UUID, order, key: tuple, entity: uuid.UUID | None = None) -> dict[uuid.UUID, dict]:
    """每个实体按叙事序取不晚于 key 的最后一条状态；存活标记取最后一条含"存活"的状态。"""
    rs = await db.rows(c, """SELECT s.entity_id, s.chapter_id, s.attrs FROM entity_state s
                              WHERE s.world_id = :w AND s.deleted_at IS NULL
                                AND (CAST(:e AS uuid) IS NULL OR s.entity_id = :e)""", w=w, e=entity)
    seq = []
    for r in rs:
        ch = order.chapter(r["chapter_id"])
        if ch and ch.key <= key:
            seq.append((ch.key, r, ch))
    seq.sort(key=lambda x: x[0])
    out: dict[uuid.UUID, dict] = {}
    for _, r, ch in seq:
        o = out.setdefault(r["entity_id"], {"alive": True})
        o.update(attrs=r["attrs"], chapter_id=r["chapter_id"], book_id=ch.book_id, chapter_no=ch.no, world_year=ch.year)
        if "存活" in (r["attrs"] or {}):
            o["alive"] = r["attrs"]["存活"] not in (False, "false", "否", 0)
    return out


@router.get("/worlds/{w}/snapshot")
async def snapshot(w: uuid.UUID, book: uuid.UUID, chapter: int, c: AsyncConnection = Depends(conn)):
    await require_role(c, w, "viewer")
    order, ch = await _point(c, w, book, chapter)
    year = ch.year
    rels = await db.rows(c, f"""SELECT r.id, r.src, r.dst, r.type, r.book_id, r.chapters, r.years, r.attrs, s.name AS src_name, d.name AS dst_name
                                  FROM relation r JOIN entity s ON s.id = r.src AND s.deleted_at IS NULL
                                                  JOIN entity d ON d.id = r.dst AND d.deleted_at IS NULL
                                 WHERE r.world_id = :w AND r.deleted_at IS NULL AND {SLICE} ORDER BY r.id""",
                        w=w, book=book, n=chapter, year=year)
    ents = await db.rows(c, "SELECT id, type, name FROM entity WHERE world_id = :w AND deleted_at IS NULL ORDER BY type, name, id", w=w)
    st = await _states_until(c, w, order, ch.key)
    colors = await _colors(c, w)
    out = []
    for e in ents:
        s = st.get(e["id"])
        out.append({**_node(e, colors), "state": s["attrs"] if s else None, "state_chapter_no": s["chapter_no"] if s else None,
                    "has_state": s is not None, "alive": s["alive"] if s else True})
    return {"book": book, "chapter": chapter, "world_year": year, "relations": [crud.norm(r) for r in rels], "entities": out}


def _parse_point(s: str) -> tuple[uuid.UUID, int]:
    try:
        b, n = s.rsplit(":", 1)
        return uuid.UUID(b), int(n)
    except ValueError:
        raise bad_request("时间点格式应为 <book>:<chapter>", value=s)


@router.get("/worlds/{w}/compare")
async def compare(w: uuid.UUID, entity: uuid.UUID, a: str, b: str, c: AsyncConnection = Depends(conn)):
    await require_role(c, w, "viewer")
    e = await db.one(c, "SELECT id, type, name FROM entity WHERE world_id = :w AND id = :id AND deleted_at IS NULL", w=w, id=entity)
    if not e:
        raise not_found("实体")
    order = await load_order(c, w)
    sides = {}
    for label, spec in (("a", a), ("b", b)):
        book, no = _parse_point(spec)
        ch = order.by_pos.get((book, no))
        if not ch:
            raise not_found("章节")
        s = (await _states_until(c, w, order, ch.key, entity)).get(entity)
        rels = await db.rows(c, f"""SELECT r.id, r.src, r.dst, r.type, r.book_id, r.chapters, r.years, o.name AS other_name
                                      FROM relation r JOIN entity o ON o.id = CASE WHEN r.src = :e THEN r.dst ELSE r.src END
                                     WHERE r.world_id = :w AND r.deleted_at IS NULL AND (r.src = :e OR r.dst = :e) AND {SLICE}
                                     ORDER BY r.id""", w=w, e=entity, book=book, n=no, year=ch.year)
        sides[label] = {"book": book, "chapter": no, "world_year": ch.year, "state": s["attrs"] if s else None,
                        "alive": s["alive"] if s else True, "relations": [crud.norm(r) for r in rels]}
    sa, sb = sides["a"]["state"] or {}, sides["b"]["state"] or {}
    diff = {k: [sa.get(k), sb.get(k)] for k in sorted(set(sa) | set(sb)) if sa.get(k) != sb.get(k)}
    ra = {(r["type"], r["src"], r["dst"]) for r in sides["a"]["relations"]}
    rb = {(r["type"], r["src"], r["dst"]) for r in sides["b"]["relations"]}
    return {"entity": e, "a": sides["a"], "b": sides["b"], "diff": diff,
            "relations_added": len(rb - ra), "relations_removed": len(ra - rb)}


@router.get("/worlds/{w}/timeline")
async def timeline(w: uuid.UUID, book: uuid.UUID | None = None, c: AsyncConnection = Depends(conn)):
    """供 vis-timeline：纵轴 groups = 人物，横轴 start = 叙事序位置（章节序号 + 事件序/1000）。"""
    await require_role(c, w, "viewer")
    order = await load_order(c, w)
    chaps = sorted((x for x in order.by_id.values() if book is None or x.book_id == book), key=lambda x: x.key)
    pos = {x.id: i + 1 for i, x in enumerate(chaps)}
    ev = await db.rows(c, """SELECT e.id, e.title, e.chapter_id, e.seq, r.entity_id, r.role
                               FROM event e JOIN event_role r ON r.event_id = e.id AND r.deleted_at IS NULL
                               JOIN entity p ON p.id = r.entity_id AND p.deleted_at IS NULL AND p.type = '人物'
                              WHERE e.world_id = :w AND e.deleted_at IS NULL""", w=w)
    st = await db.rows(c, """SELECT s.entity_id, s.chapter_id, s.attrs FROM entity_state s
                               JOIN entity p ON p.id = s.entity_id AND p.deleted_at IS NULL AND p.type = '人物'
                              WHERE s.world_id = :w AND s.deleted_at IS NULL""", w=w)
    items, used = [], set()
    for r in ev:
        if r["chapter_id"] in pos:
            ch = order.chapter(r["chapter_id"])
            used.add(r["entity_id"])
            items.append({"id": f"ev:{r['id']}:{r['entity_id']}", "group": r["entity_id"], "kind": "event", "content": r["title"],
                          "role": r["role"], "start": pos[r["chapter_id"]] + r["seq"] / 1000, "chapter_no": ch.no, "book": ch.book_id})
    last_realm: dict[uuid.UUID, Any] = {}
    for r in sorted((r for r in st if r["chapter_id"] in pos), key=lambda r: order.chapter(r["chapter_id"]).key):
        ch, a = order.chapter(r["chapter_id"]), r["attrs"] or {}
        e = r["entity_id"]
        base = {"group": e, "start": pos[r["chapter_id"]], "chapter_no": ch.no, "book": ch.book_id}
        if "境界" in a and a["境界"] != last_realm.get(e):
            items.append({**base, "id": f"realm:{e}:{r['chapter_id']}", "kind": "realm", "content": f"{last_realm.get(e) or '—'} → {a['境界']}"})
            last_realm[e] = a["境界"]
            used.add(e)
        if a.get("存活") in (False, "false", "否"):
            items.append({**base, "id": f"death:{e}:{r['chapter_id']}", "kind": "death", "content": "死亡"})
            used.add(e)
    names = {r["id"]: r["name"] for r in await db.rows(c, "SELECT id, name FROM entity WHERE world_id = :w AND type = '人物' AND deleted_at IS NULL", w=w)}
    groups = [{"id": i, "content": names[i]} for i in sorted(used, key=lambda i: (names.get(i, ""), str(i))) if i in names]
    items.sort(key=lambda x: (x["start"], x["id"]))
    return {"groups": groups, "items": items,
            "axis": [{"pos": pos[x.id], "book": x.book_id, "book_name": x.book_name, "no": x.no, "world_year": x.year} for x in chaps]}
