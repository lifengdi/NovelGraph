"""本地 Worker 使用的接口（docs/dev/api-worker.md；前缀 /worker）。

鉴权：`Authorization: Bearer ngd_…`（deps.device）；业务事务以设备所属用户身份开（deps.device_conn，RLS 照常生效）。
任务的领取、心跳、回传、完成全部带围栏条件（18.2）：status='running' AND worker_id=设备 AND attempts=attempt AND lease_until>now()。
"""
from __future__ import annotations

import logging
import uuid
from typing import Any

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncConnection

from .. import crud, db
from ..config import get_settings
from ..deps import Device, device, device_conn, need_scope
from ..errors import ApiError, bad_request, not_found
from ..security import b64e
from ..services import apply as ap
from ..services import retrieve as rag
from ..services import sync_apply as sa
from . import worlds as worlds_router

log = logging.getLogger("novelgraph.worker")
router = APIRouter(prefix="/worker", tags=["worker"])

ASK_KINDS = ("ask", "search_body")
SYNC_APPLY_KINDS = ("sync_chapter", "summarize")     # complete 时按世界同步模式自动写入（18.4）
# 可领取条件（网关推送与补扫也用）：问答只给提问者本人（K15）；其余只给 editor/owner；轮换中的世界不领
CLAIMABLE = """w.deleted_at IS NULL AND w.rotation IS NULL
     AND ((t.kind IN ('ask','search_body') AND t.created_by = app_uid() AND t.world_id = ANY((SELECT app_user_worlds('viewer'))::uuid[]))
       OR (t.kind NOT IN ('ask','search_body') AND t.world_id = ANY((SELECT app_user_worlds('editor'))::uuid[])))"""


def _fence_err() -> ApiError:
    return ApiError(409, "lease_lost", "任务已被别人接手、已结束或租约已过期，请放弃")


def public_settings(s: dict | None) -> dict:
    """只带 Worker 需要的非敏感配置：同步模式/阈值、AI 设置（抽取阈值、任务开关与优先级、提示词模板、问答默认范围…）。
    键名以前端 AI 设置页（frontend/src/views/world/AiSettingsView.vue）实际写入的为准。"""
    s = s or {}
    return {"sync": s.get("sync") or {}, "ai": s.get("ai") or {}}


# ---------------- 身份与密钥 ----------------
@router.get("/me")
async def me(d: Device = Depends(device), c: AsyncConnection = Depends(device_conn)):
    need_scope(d, "tasks")
    u = await db.one(c, "SELECT id, username FROM app_user WHERE id = app_uid()")
    ws = await db.rows(c, """SELECT w.id, w.name, m.role, w.key_version, w.rotation, w.encrypt_body, w.settings
                               FROM world w JOIN world_member m ON m.world_id = w.id AND m.user_id = app_uid()
                              WHERE w.deleted_at IS NULL ORDER BY w.created_at""")
    for x in ws:
        x["settings"] = public_settings(x["settings"])
    return {"user_id": str(d.user_id), "username": u["username"] if u else None, "device_id": str(d.id), "config": d.config,
            "scopes": d.scopes, "worlds": ws}


@router.get("/keypair")
async def keypair(d: Device = Depends(device)):
    """私钥密文：只在 Worker `login` 时用一次。读 user_keypair 要走鉴权连接。"""
    need_scope(d, "tasks")
    async with db.tx("auth", d.user_id) as c:
        r = await db.one(c, """SELECT k.key_no, k.private_cipher, k.private_nonce, k.kdf_salt, k.kdf_params, pk.ecdh_pub, pk.sign_pub
                                 FROM user_keypair k JOIN user_public_key pk USING (user_id, key_no)
                                WHERE k.user_id = :u ORDER BY k.key_no DESC LIMIT 1""", u=d.user_id)
    if not r:
        raise not_found("密钥对")
    return {k: (b64e(bytes(v)) if isinstance(v, (bytes, memoryview)) else v) for k, v in r.items()}


@router.get("/worlds/{w}/keys")
async def world_keys(w: uuid.UUID, d: Device = Depends(device), c: AsyncConnection = Depends(device_conn)):
    need_scope(d, "tasks")
    return await worlds_router.my_world_keys(w, c)


# ---------------- 任务 ----------------
class ClaimIn(BaseModel):
    kinds: list[str] | None = None
    skip: dict[str, list[uuid.UUID]] = {}      # {任务类型: [世界 id]}：这些世界在 AI 设置里关闭了该类型，不要领


@router.post("/tasks/claim")
async def claim(body: ClaimIn | None = None, d: Device = Depends(device), c: AsyncConnection = Depends(device_conn)):
    need_scope(d, "tasks")
    lease = get_settings().worker_lease_seconds
    # 回收：租约过期且次数用尽的任务置 dead（18.2 的回收作业在领取时顺带做）
    await db.execute(c, """UPDATE ai_task t SET status = 'dead', error = coalesce(error, 'lease expired'), finished_at = now(), lease_until = NULL
                            WHERE status = 'running' AND lease_until < now() AND attempts >= max_attempts""")
    row = await db.one(c, f"""
        WITH cand AS (
          SELECT t.id FROM ai_task t JOIN world w ON w.id = t.world_id
           WHERE {CLAIMABLE}
             AND (CAST(:kinds AS jsonb) IS NULL OR t.kind IN (SELECT jsonb_array_elements_text(CAST(:kinds AS jsonb))))
             AND NOT EXISTS (SELECT 1 FROM jsonb_each(CAST(:skip AS jsonb)) sk
                              WHERE sk.key = t.kind AND sk.value ? CAST(t.world_id AS text))
             AND (t.status = 'queued' OR (t.status = 'running' AND t.lease_until < now())) AND t.attempts < t.max_attempts
           ORDER BY t.priority, t.created_at FOR UPDATE OF t SKIP LOCKED LIMIT 1)
        UPDATE ai_task t SET status = 'running', worker_id = :me, attempts = t.attempts + 1, error = NULL,
                             lease_until = now() + make_interval(secs => :lease)
          FROM cand WHERE t.id = cand.id
        RETURNING t.id, t.world_id, t.kind, t.payload, t.attempts AS attempt, t.priority""",
                       kinds=(body.kinds if body and body.kinds else None),
                       skip={k: [str(x) for x in v] for k, v in (body.skip if body else {}).items()}, me=d.id, lease=lease)
    return {"task": row}


class FenceIn(BaseModel):
    attempt: int


@router.post("/tasks/{tid}/heartbeat")
async def heartbeat(tid: int, body: FenceIn, d: Device = Depends(device), c: AsyncConnection = Depends(device_conn)):
    need_scope(d, "tasks")
    n = await db.execute(c, """UPDATE ai_task SET lease_until = now() + make_interval(secs => :lease)
                                WHERE id = :id AND status = 'running' AND worker_id = :me AND attempts = :a AND lease_until > now()""",
                         id=tid, me=d.id, a=body.attempt, lease=get_settings().worker_lease_seconds)
    if not n:
        raise _fence_err()
    return {"ok": True}


@router.post("/tasks/{tid}/yield")
async def yield_task(tid: int, body: FenceIn, d: Device = Depends(device), c: AsyncConnection = Depends(device_conn)):
    """被问答抢占：放回队列，不消耗重试次数。"""
    need_scope(d, "tasks")
    n = await db.execute(c, """UPDATE ai_task SET status = 'queued', worker_id = NULL, lease_until = NULL, attempts = attempts - 1
                                WHERE id = :id AND status = 'running' AND worker_id = :me AND attempts = :a""",
                         id=tid, me=d.id, a=body.attempt)
    if not n:
        raise _fence_err()
    await db.execute(c, "SELECT pg_notify('ai_task_new', :id)", id=str(tid))
    return {"ok": True}


class SuggestionItem(BaseModel):
    seq: int = Field(ge=0)
    kind: str
    target: dict[str, Any]
    base_versions: dict[str, int] = {}
    evidence: dict[str, Any] = {}
    confidence: float | None = Field(None, ge=0, le=1)


class SuggestionsIn(BaseModel):
    attempt: int
    items: list[SuggestionItem] = Field(max_length=500)


@router.post("/tasks/{tid}/suggestions")
async def post_suggestions(tid: int, body: SuggestionsIn, d: Device = Depends(device), c: AsyncConnection = Depends(device_conn)):
    need_scope(d, "suggestions:write")
    for it in body.items:
        if it.kind not in ap.ALL_KINDS:
            raise bad_request(f"未知的建议类型：{it.kind}")
    world = await db.scalar(c, """SELECT world_id FROM ai_task WHERE id = :id AND status = 'running' AND worker_id = :me
                                    AND attempts = :a AND lease_until > now()""", id=tid, me=d.id, a=body.attempt)
    if not world:
        raise _fence_err()
    n = 0
    for it in body.items:   # 围栏 INSERT（再带一次条件）；(task_id, attempt, seq) 唯一，重复回报不产生重复建议
        n += await db.execute(c, """
            INSERT INTO ai_suggestion (world_id, task_id, attempt, seq, kind, target, base_versions, evidence, confidence)
            SELECT :w, :id, :a, :seq, :k, CAST(:t AS jsonb), CAST(:bv AS jsonb), CAST(:ev AS jsonb), :conf
             WHERE EXISTS (SELECT 1 FROM ai_task WHERE id = :id AND status = 'running' AND worker_id = :me AND attempts = :a AND lease_until > now())
            ON CONFLICT (task_id, attempt, seq) DO NOTHING""",
                           w=world, id=tid, a=body.attempt, seq=it.seq, k=it.kind, t=it.target, bv=it.base_versions, ev=it.evidence,
                           conf=it.confidence, me=d.id)
    return {"inserted": n, "duplicates": len(body.items) - n}


class CompleteIn(BaseModel):
    attempt: int
    ok: bool
    error: str | None = Field(None, max_length=2000)


@router.post("/tasks/{tid}/complete")
async def complete(tid: int, body: CompleteIn, d: Device = Depends(device), c: AsyncConnection = Depends(device_conn)):
    need_scope(d, "tasks")
    task = await db.one(c, """UPDATE ai_task SET status = CASE WHEN :ok THEN 'done' ELSE 'failed' END, finished_at = now(), lease_until = NULL,
                                     error = CASE WHEN :ok THEN NULL ELSE coalesce(:err, 'worker reported failure') END,
                                     payload = CASE WHEN kind IN ('ask','search_body') THEN payload - 'cipher' - 'nonce' ELSE payload END
                               WHERE id = :id AND status = 'running' AND worker_id = :me AND attempts = :a AND lease_until > now()
                           RETURNING id, world_id, kind, payload, created_by""", id=tid, me=d.id, a=body.attempt, ok=body.ok, err=body.error)
    if not task:
        raise _fence_err()
    await db.execute(c, "UPDATE ai_suggestion SET status = 'stale' WHERE task_id = :id AND attempt < :a AND status = 'pending'",
                     id=tid, a=body.attempt)
    sync: dict | None = None
    if body.ok and task["kind"] in SYNC_APPLY_KINDS:
        sp = await c.begin_nested()
        try:
            if task["kind"] == "summarize":      # 手动提交的摘要任务没有 payload.mode：按世界同步模式决定是否直接写入（只写通过白名单与阈值的摘要）
                mode = (((await sa.world_settings(c, task["world_id"])).get("sync")) or {}).get("mode", "review")
                task = {**task, "payload": {**(task["payload"] or {}), "mode": mode}}
            sync = await sa.apply_sync_task(c, task, d.user_id, body.attempt)
            await sp.commit()
        except Exception:  # noqa: BLE001  同步应用失败不能让任务完成回报失败；建议仍是 pending，用户可手动审核
            await sp.rollback()
            log.exception("sync apply failed for task %s", tid)
    await sa.notify_task_result(c, task, body.ok, body.error)
    return {"ok": True, "status": "done" if body.ok else "failed", "sync": sync}


# ---------------- 章节密文与列表 ----------------
@router.get("/worlds/{w}/chapters/{cid}")
async def get_chapter(w: uuid.UUID, cid: uuid.UUID, d: Device = Depends(device), c: AsyncConnection = Depends(device_conn)):
    need_scope(d, "chapters:read")
    r = await db.one(c, """SELECT id, book_id, no, title, outline, body_cipher, body_nonce, body_plain, key_version, body_rev, body_hash
                             FROM chapter WHERE id = :id AND world_id = :w AND deleted_at IS NULL""", id=cid, w=w)
    if not r:
        raise not_found("章节")
    return crud.norm(r)


@router.get("/worlds/{w}/chapters")
async def list_chapters(w: uuid.UUID, book: uuid.UUID | None = None, d: Device = Depends(device),
                        c: AsyncConnection = Depends(device_conn)):
    need_scope(d, "chapters:read")
    return await db.rows(c, """SELECT id, book_id, no, body_hash, body_rev, key_version FROM chapter
                                WHERE world_id = :w AND deleted_at IS NULL AND (CAST(:b AS uuid) IS NULL OR book_id = :b)
                                ORDER BY book_id, no""", w=w, b=book)


# ---------------- 抽取上下文 ----------------
@router.get("/worlds/{w}/context")
async def context(w: uuid.UUID, book: uuid.UUID | None = None, max_chapter: int | None = None, d: Device = Depends(device),
                  c: AsyncConnection = Depends(device_conn)):
    """抽取/同步用上下文：实体名单（含 version，供 base_versions）、本章前人物状态、名单内有效关系（含 version）、地图层、世界设置。"""
    need_scope(d, "tasks")
    s = await db.scalar(c, "SELECT settings FROM world WHERE id = :w AND deleted_at IS NULL", w=w)
    if s is None:
        raise not_found("世界")
    try:
        cap = int((s.get("ai") or {}).get("max_entities") or 300)
    except (TypeError, ValueError):
        cap = 300
    cap = max(20, min(cap, 1000))
    ents = await db.rows(c, """
        SELECT e.id, e.type, e.name, e.aliases, e.version,
               EXISTS (SELECT 1 FROM appearance a WHERE a.entity_id = e.id AND a.book_id = :b AND a.deleted_at IS NULL) AS in_book
          FROM entity e WHERE e.world_id = :w AND e.deleted_at IS NULL
         ORDER BY in_book DESC, e.updated_at DESC, e.name LIMIT :cap""", w=w, b=book, cap=cap)
    ids = [str(e["id"]) for e in ents]
    states, rels = [], []
    if ids and max_chapter is not None:    # 本章之前每个人物最近一次的状态
        states = await db.rows(c, """
            SELECT DISTINCT ON (st.entity_id) st.entity_id, ch.no AS chapter_no, st.chapter_id, st.attrs
              FROM entity_state st JOIN chapter ch ON ch.id = st.chapter_id
             WHERE st.world_id = :w AND st.deleted_at IS NULL AND ch.deleted_at IS NULL AND ch.no < :mc
                   AND (CAST(:b AS uuid) IS NULL OR ch.book_id = :b)
                   AND st.entity_id IN (SELECT CAST(jsonb_array_elements_text(CAST(:ids AS jsonb)) AS uuid))
             ORDER BY st.entity_id, ch.no DESC""", w=w, b=book, mc=max_chapter, ids=ids)
    if ids:       # 名单内实体之间仍有效的关系：用于去重 new_relation、定位 end_relation
        rels = await db.rows(c, """
            SELECT r.id, r.src, r.dst, r.type, r.version, r.book_id, r.chapters FROM relation r
             WHERE r.world_id = :w AND r.deleted_at IS NULL
                   AND r.src IN (SELECT CAST(jsonb_array_elements_text(CAST(:ids AS jsonb)) AS uuid))
                   AND r.dst IN (SELECT CAST(jsonb_array_elements_text(CAST(:ids AS jsonb)) AS uuid))
                   AND (CAST(:b AS uuid) IS NULL OR r.book_id IS NULL OR r.book_id = :b)
                   AND (CAST(:mc AS int) IS NULL OR r.chapters IS NULL OR upper_inf(r.chapters) OR upper(r.chapters) > :mc)
             ORDER BY r.updated_at DESC LIMIT 1000""", w=w, b=book, mc=max_chapter, ids=ids)
    layer = await db.scalar(c, """SELECT id FROM map_layer WHERE world_id = :w AND deleted_at IS NULL
                                   ORDER BY (parent_id IS NOT NULL), name LIMIT 1""", w=w)
    return {"entities": [crud.norm(e) for e in ents], "relation_types": s.get("relation_types") or [],
            "realm_order": s.get("realm_order") or [], "states": [crud.norm(x) for x in states],
            "relations": [crud.norm(r) for r in rels], "map_layer_id": str(layer) if layer else None,
            "settings": public_settings(s)}


@router.get("/worlds/{w}/entities")
async def entities_by_ids(w: uuid.UUID, ids: str = Query("", description="逗号分隔的实体 id，最多 200 个"),
                          d: Device = Depends(device), c: AsyncConnection = Depends(device_conn)):
    """实体详情（summary、attrs、aliases、type、tags、version），供 embed_entities / classify / ooc_check / dedup。"""
    need_scope(d, "tasks")
    try:
        want = [str(uuid.UUID(x.strip())) for x in ids.split(",") if x.strip()]
    except ValueError:
        raise bad_request("ids 必须是逗号分隔的 UUID") from None
    if len(want) > 200:
        raise bad_request("一次最多 200 个实体")
    if not want:
        return {"items": []}
    rows = await db.rows(c, """
        SELECT e.id, e.type, e.name, e.aliases, e.summary, e.attrs, e.tags, e.version FROM entity e
         WHERE e.world_id = :w AND e.deleted_at IS NULL
               AND e.id IN (SELECT CAST(jsonb_array_elements_text(CAST(:ids AS jsonb)) AS uuid))""", w=w, ids=want)
    return {"items": [crud.norm(r) for r in rows]}


class RetrieveIn(BaseModel):
    terms: list[str] = []
    embedding: list[float] | None = None
    book_id: uuid.UUID | None = None
    max_chapter: int | None = None
    k: int = Field(20, ge=1, le=50)


@router.post("/worlds/{w}/retrieve")
async def retrieve(w: uuid.UUID, body: RetrieveIn, d: Device = Depends(device), c: AsyncConnection = Depends(device_conn)):
    need_scope(d, "tasks")
    if not await db.scalar(c, "SELECT 1 FROM world_member WHERE world_id = :w AND user_id = app_uid()", w=w):
        raise not_found("世界")
    return await rag.retrieve(c, w, terms=body.terms, embedding=body.embedding, book_id=body.book_id,
                              max_chapter=body.max_chapter, k=body.k)


class EmbItem(BaseModel):
    entity_id: uuid.UUID
    src_hash: str
    embedding: list[float]


class EmbeddingsIn(BaseModel):
    items: list[EmbItem] = Field(max_length=200)


@router.post("/worlds/{w}/embeddings")
async def put_embeddings(w: uuid.UUID, body: EmbeddingsIn, d: Device = Depends(device), c: AsyncConnection = Depends(device_conn)):
    need_scope(d, "suggestions:write")
    for it in body.items:
        if len(it.embedding) != rag.DIM:
            raise bad_request(f"embedding 必须是 {rag.DIM} 维（bge-m3）")
    for it in body.items:
        await db.execute(c, """INSERT INTO entity_embedding (entity_id, world_id, model, src_hash, embedding)
                               SELECT e.id, e.world_id, 'bge-m3', :h, CAST(:v AS vector) FROM entity e
                                WHERE e.id = :e AND e.world_id = :w AND e.deleted_at IS NULL
                               ON CONFLICT (entity_id, model) DO UPDATE SET src_hash = EXCLUDED.src_hash, embedding = EXCLUDED.embedding""",
                         e=it.entity_id, w=w, h=it.src_hash, v=it.embedding)
    return {"ok": True, "n": len(body.items)}


@router.get("/worlds/{w}/export-pack")
async def export_pack(w: uuid.UUID, book: uuid.UUID | None = None, d: Device = Depends(device), c: AsyncConnection = Depends(device_conn)):
    """设定类导出包（Markdown zip，不含正文）。由分析同事的 services/exporter.py 生成；还没有就返回 501。"""
    need_scope(d, "chapters:read")
    if not await db.scalar(c, "SELECT 1 FROM world_member WHERE world_id = :w AND user_id = app_uid()", w=w):
        raise not_found("世界")
    try:
        from ..services import exporter  # type: ignore[attr-defined]
    except ImportError:
        raise ApiError(501, "not_implemented", "导出服务（services/exporter.py）尚未提供") from None
    import inspect
    for name in ("build_export_pack", "build_markdown_pack", "export_markdown_zip", "build_pack"):
        fn = getattr(exporter, name, None)
        if fn:
            data = fn(c, w, book)
            if inspect.isawaitable(data):
                data = await data
            return Response(bytes(data), media_type="application/zip")
    raise ApiError(501, "not_implemented", "services/exporter.py 里没有找到导出包函数（build_export_pack 等）")
