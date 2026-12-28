"""章节同步的写入与撤销（7.7、18.4、R26、R27）。

- `apply_sync_task`：Worker 完成 sync_chapter 任务时调用；auto 模式下把通过检查的建议写库并记一个 sync_batch，其余留 pending。
- `accept_suggestions`：人工采纳（审核弹窗勾选）；能确定章节时也建一个 sync_batch(mode=review)，便于整批撤销。
- `undo_batch`：按 batch_id 逆序回放 history.before。
"""
from __future__ import annotations

import logging
import re
import uuid
from typing import Any

from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection

from .. import db
from ..errors import ApiError, _pg_error, forbidden, not_found
from . import apply as ap

log = logging.getLogger("novelgraph.sync")

# undo 能处理的表 → 主键列（history.row_id 用 | 连接这些列的值）
PKS: dict[str, list[str]] = {
    "entity": ["id"], "relation": ["id"], "event": ["id"], "chapter": ["id"], "map_feature": ["id"],
    "entity_state": ["entity_id", "chapter_id"], "event_role": ["event_id", "entity_id", "role"],
    "appearance": ["entity_id", "book_id", "chapters"], "foreshadow_entity": ["foreshadow_id", "entity_id"],
}
_STRIPPED = re.compile(r"(cipher|nonce|body_plain|search_tsv|embedding|wrapped_dek|signature|token_hash)")   # 与 write_history() 一致
_VOLATILE = {"version", "updated_at"}
_COL = re.compile(r"^[a-z_][a-z0-9_]*$")


async def world_settings(c: AsyncConnection, w: uuid.UUID) -> dict:
    return await db.scalar(c, "SELECT settings FROM world WHERE id = :w", w=w) or {}


async def notify(c: AsyncConnection, user: uuid.UUID | None, world: uuid.UUID, kind: str, title: str, link: str | None = None) -> None:
    """通知失败（对方已不是成员等）不影响主流程。"""
    if not user:
        return
    sp = await c.begin_nested()
    try:
        await db.execute(c, "SELECT notify(:u, :w, :k, :t, :l)", u=user, w=world, k=kind, t=title, l=link)
        await sp.commit()
    except Exception:  # noqa: BLE001
        await sp.rollback()


async def create_batch(c: AsyncConnection, world: uuid.UUID, chapter: uuid.UUID, user: uuid.UUID, mode: str) -> uuid.UUID:
    bid = uuid.uuid4()
    await db.execute(c, """INSERT INTO sync_batch (id, world_id, chapter_id, mode, n_changes, created_by)
                           VALUES (:id, :w, :c, :m, 0, :u)""", id=bid, w=world, c=chapter, m=mode, u=user)
    await db.execute(c, "SELECT set_config('app.batch_id', :b, true)", b=str(bid))
    return bid


async def _close_batch(c: AsyncConnection, bid: uuid.UUID, n: int) -> None:
    await db.execute(c, "SELECT set_config('app.batch_id', '', true)")
    await db.execute(c, "UPDATE sync_batch SET n_changes = :n WHERE id = :id", n=n, id=bid)


async def _mark_accepted(c: AsyncConnection, sid: int, user: uuid.UUID) -> None:
    await db.execute(c, "UPDATE ai_suggestion SET status = 'accepted', decided_by = :u, decided_at = now() WHERE id = :id", u=user, id=sid)


# ---------------- 自动同步 ----------------
async def apply_sync_task(c: AsyncConnection, task: dict, user: uuid.UUID, attempt: int) -> dict:
    """task: ai_task 行（含 world_id、payload、created_by）。device 用户即 `user`（业务连接已设 app.user_id）。"""
    w, payload = task["world_id"], task["payload"] or {}
    pend = await db.rows(c, """SELECT id, kind, target, base_versions, evidence, confidence FROM ai_suggestion
                                WHERE task_id = :t AND attempt = :a AND status = 'pending' ORDER BY seq""", t=task["id"], a=attempt)
    out = {"pending": len(pend), "applied": 0, "batch_id": None}
    if not pend:
        return out
    settings = await world_settings(c, w)
    role = await db.scalar(c, "SELECT role FROM world_member WHERE world_id = :w AND user_id = :u", w=w, u=user)
    auto = (payload.get("mode") == "auto" and (settings.get("sync") or {}).get("mode") == "auto" and role in ("editor", "owner"))
    chapter = payload.get("chapter_id")
    eligible = [s for s in pend if ap.auto_allowed(s["kind"], s["target"], s["confidence"], settings)] if auto and chapter else []
    if eligible:
        outer = await c.begin_nested()
        bid = await create_batch(c, w, uuid.UUID(str(chapter)), user, "auto")
        applied = 0
        for s in eligible:
            sp = await c.begin_nested()
            try:
                await ap.apply_suggestion(c, w, s, user)
                await _mark_accepted(c, s["id"], user)
                await sp.commit()
                applied += 1
            except (ApiError, DBAPIError):    # 版本不符、目标已不存在、约束冲突：降级为待审核
                await sp.rollback()
        if applied:
            await _close_batch(c, bid, applied)
            await outer.commit()
            out.update(applied=applied, batch_id=str(bid))
        else:
            await outer.rollback()
            await db.execute(c, "SELECT set_config('app.batch_id', '', true)")
    out["pending"] = len(pend) - out["applied"]
    if out["pending"]:
        await notify(c, task.get("created_by"), w, "sync_review", f"有 {out['pending']} 条待审核的同步变更",
                     f"/w/{w}/ai?task={task['id']}")
    return out


async def notify_task_result(c: AsyncConnection, task: dict, ok: bool, error: str | None) -> None:
    if task["kind"] in ("ask", "search_body"):
        return
    if ok and task["kind"] == "sync_chapter":
        return    # 同步任务只在有待审核变更时通知（见 apply_sync_task）
    title = f"AI 任务完成：{task['kind']}" if ok else f"AI 任务失败：{task['kind']}（{(error or '未知错误')[:80]}）"
    await notify(c, task.get("created_by"), task["world_id"], "ai_task_done" if ok else "ai_task_failed", title, f"/w/{task['world_id']}/ai")


# ---------------- 人工采纳 ----------------
async def accept_suggestions(c: AsyncConnection, world: uuid.UUID, user: uuid.UUID, ids: list[int], *,
                             chapter_id: uuid.UUID | None = None, strict: bool = False) -> dict:
    """逐条采纳；每条独立保存点，失败的条目不影响其余。strict=True（单条采纳）时把第一个错误原样抛出。"""
    sugs = await db.rows(c, """SELECT s.id, s.kind, s.target, s.base_versions, s.evidence, s.status, t.payload AS task_payload
                                 FROM ai_suggestion s JOIN ai_task t ON t.id = s.task_id
                                WHERE s.world_id = :w AND s.id IN (SELECT CAST(jsonb_array_elements_text(CAST(:ids AS jsonb)) AS bigint))
                                ORDER BY s.id FOR UPDATE OF s""", w=world, ids=ids)
    found = {s["id"] for s in sugs}
    results: list[dict] = [{"id": i, "ok": False, "code": "not_found", "message": "建议不存在"} for i in ids if i not in found]
    if strict and results:
        raise not_found("建议")
    ch = chapter_id
    if ch is None:
        for s in sugs:
            cand = (s["evidence"] or {}).get("chapter_id") or (s["task_payload"] or {}).get("chapter_id")
            if cand:
                ch = cand
                break
    if not any(s["kind"] != "warning" for s in sugs):
        ch = None        # 只有警告：不写库，不建批次
    if ch and not await db.scalar(c, "SELECT 1 FROM chapter WHERE id = :c AND world_id = :w", c=ch, w=world):
        ch = None
    outer = await c.begin_nested()
    bid = await create_batch(c, world, uuid.UUID(str(ch)), user, "review") if ch else None
    ok_n = n_acc = 0
    for s in sugs:
        if s["status"] != "pending":
            err: Exception = ApiError(409, "invalid_state", f"建议已是 {s['status']} 状态")
            if strict:
                await outer.rollback()
                raise err
            results.append({"id": s["id"], "ok": False, "code": "invalid_state", "message": str(err)})
            continue
        sp = await c.begin_nested()
        try:
            r = await ap.apply_suggestion(c, world, s, user)
            await _mark_accepted(c, s["id"], user)
            await sp.commit()
            ok_n += s["kind"] != "warning"
            n_acc += 1
            results.append({"id": s["id"], "ok": True, **r})
        except (ApiError, DBAPIError) as e:
            await sp.rollback()
            a = e if isinstance(e, ApiError) else _pg_error(e)
            if strict:
                await outer.rollback()
                await db.execute(c, "SELECT set_config('app.batch_id', '', true)")
                raise a
            results.append({"id": s["id"], "ok": False, "code": a.code, "message": a.message, "details": a.details})
    if bid:
        if ok_n:
            await _close_batch(c, bid, ok_n)
            await outer.commit()
        else:
            await outer.rollback()
            await db.execute(c, "SELECT set_config('app.batch_id', '', true)")
            bid = None
    else:
        await outer.commit()
    return {"batch_id": str(bid) if bid else None, "accepted": n_acc, "results": results}


# ---------------- 撤销（R27）----------------
def _clean(row: dict | None) -> dict | None:
    if row is None:
        return None
    return {k: v for k, v in row.items() if k not in _VOLATILE and not _STRIPPED.search(k)}


def _where(tbl: str, row_id: str) -> tuple[str, dict]:
    pk = PKS[tbl]
    parts = row_id.split("|", len(pk) - 1)
    return " AND ".join(f"t.{k}::text = :p{i}" for i, k in enumerate(pk)), {f"p{i}": v for i, v in enumerate(parts)}


async def undo_batch(c: AsyncConnection, world: uuid.UUID, batch: uuid.UUID, user: uuid.UUID, *, force: bool = False) -> dict:
    b = await db.one(c, "SELECT id, created_by, undone_at, mode FROM sync_batch WHERE id = :b AND world_id = :w FOR UPDATE", b=batch, w=world)
    if not b:
        raise not_found("同步批次")
    role = await db.scalar(c, "SELECT role FROM world_member WHERE world_id = :w AND user_id = :u", w=world, u=user)
    if role == "owner":
        pass
    elif role == "editor" and b["created_by"] == user:
        pass
    else:
        raise forbidden("只能撤销自己创建的批次（所有者可撤销任何批次）")
    if b["undone_at"]:
        raise ApiError(409, "invalid_state", "这个批次已经撤销过了")
    hist = await db.rows(c, "SELECT id, tbl, row_id, op, before, after FROM history WHERE batch_id = :b ORDER BY id DESC", b=batch)
    conflicts: list[dict] = []
    skipped: list[dict] = []
    not_restorable: list[dict] = []
    undone = 0
    entities: set[uuid.UUID] = set()
    touched: set[tuple] = set()
    skip_rows: set[tuple] = set()       # 有冲突的行：同一行较旧的历史也不再回放
    for h in hist:
        tbl = h["tbl"]
        if tbl not in PKS:
            continue
        where, params = _where(tbl, h["row_id"])
        cur = await db.scalar(c, f"SELECT to_jsonb(t) FROM {tbl} t WHERE {where}", **params)
        ref = {"tbl": tbl, "row_id": h["row_id"], "op": h["op"]}
        key = (tbl, h["row_id"])
        # 同一行在本批里有多条历史时，较新的那条刚被本次撤销写回过，较旧的不再做冲突比对
        if key not in touched and (cur is None or _clean(cur) != _clean(h["after"])):
            conflicts.append({**ref, "reason": "missing" if cur is None else "modified"})
            touched.add(key)
            skip_rows.add(key)
            continue
        if key in skip_rows:
            continue
        if h["op"] == "I":
            await db.execute(c, f"UPDATE {tbl} t SET deleted_at = now() WHERE {where}", **params)
        elif h["op"] == "U":
            cols = [k for k in (h["before"] or {}) if k not in _VOLATILE and _COL.match(k)]
            if _clean(h["before"]) == _clean(h["after"]):      # 只有密文或索引列变了：history 不记这些列
                touched.add(key)
                if tbl == "chapter":                             # 章节摘要密文无法回写
                    not_restorable.append(ref)
                continue
            sets = ", ".join(f"{k} = r.{k}" for k in cols)
            await db.execute(c, f"UPDATE {tbl} t SET {sets} FROM jsonb_populate_record(NULL::{tbl}, CAST(:bf AS jsonb)) r WHERE {where}",
                             bf=h["before"], **params)
        else:
            not_restorable.append(ref)
            continue
        undone += 1
        touched.add(key)
        if tbl == "entity":
            entities.add(uuid.UUID(h["row_id"]))
    if conflicts and not force:
        raise ApiError(409, "undo_conflict", "批次里有对象在同步之后被改过，撤销会覆盖它们", {"conflicts": conflicts})
    skipped = conflicts
    for e in entities:
        await ap.reindex_entity(c, world, e)
    await db.execute(c, "UPDATE sync_batch SET undone_at = now() WHERE id = :b", b=batch)
    return {"undone": undone, "skipped": skipped, "not_restorable": not_restorable}
