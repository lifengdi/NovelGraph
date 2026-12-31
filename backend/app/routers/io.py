"""导入导出与任务（8、16.10）。

设计：008 起业务连接（novel_app）只能插入 job 和把 queued 改成 cancelled，不能改 status / result_key。
所以导入、导出任务的状态更新一律走定义者函数 job_progress() / job_import_mark()（只授权业务连接，调用者必须是任务创建者，
合法状态转移，result_key 必须在 worlds/<w>/ 下）。Web 进程不再使用 novel_cron（第 7 轮 G7）。
任务执行时再核验一次发起人的成员身份（H4）。
"""
from __future__ import annotations

import json
import uuid
from typing import Any, Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncConnection

from .. import db, storage
from ..config import get_settings
from ..deps import Principal, client_ip, conn, principal, rate_limit, require_role
from ..errors import ApiError, bad_request, not_found
from ..services import exporter, importer

router = APIRouter(tags=["io"])

JOB_COLS = "id, world_id, kind, status, params, size_bytes, error, created_by, created_at, expires_at, (result_key IS NOT NULL) AS has_file"


async def _audit(c: AsyncConnection, action: str, target: str, request: Request) -> None:
    await db.execute(c, "SELECT audit(:a, :t, CAST(:ip AS inet))", a=action, t=target, ip=client_ip(request))


async def _job(c: AsyncConnection, job: uuid.UUID, kind: str | None = None, w: uuid.UUID | None = None) -> dict:
    j = await db.one(c, f"SELECT {JOB_COLS}, result_key FROM job WHERE id = :j AND (CAST(:k AS text) IS NULL OR kind = :k) "
                        f"AND (CAST(:w AS uuid) IS NULL OR world_id = :w)", j=job, k=kind, w=w)
    if not j:
        raise not_found("任务")
    return j


def _pub(j: dict) -> dict:
    return {k: v for k, v in j.items() if k != "result_key"}


# ---------------- 导入 ----------------
@router.post("/worlds/{w}/import")
async def upload_import(w: uuid.UUID, request: Request, file: UploadFile = File(...), c: AsyncConnection = Depends(conn),
                        p: Principal = Depends(principal)):
    await require_role(c, w, "editor")
    raw = await file.read(importer.MAX_BYTES + 1)
    if len(raw) > importer.MAX_BYTES:
        raise ApiError(413, "too_large", "导入文件太大（上限 20MB）")
    jid = uuid.uuid4()
    async with db.tx("app", p.user_id) as c2:          # 先单独提交：之后 cron 连接才看得到这条任务
        await db.execute(c2, "INSERT INTO job (id, world_id, kind, params, created_by) VALUES (:id, :w, 'import', CAST(:p AS jsonb), :u)",
                         id=jid, w=w, p={"filename": file.filename or "upload.md", "bytes": len(raw)}, u=p.user_id)
    storage.put(f"worlds/{w}/imports/{jid}.src", raw)
    if importer.parse_inline(file.filename or "upload.md", len(raw)):
        await _parse_now(c, jid, p)
    return _pub(await _job(c, jid))


async def _parse_now(c: AsyncConnection, jid: uuid.UUID, p: Principal) -> None:
    if await importer.process_import_job(jid, p.user_id) == "failed":
        err = (await _job(c, jid))["error"]
        raise ApiError(422, "import_failed", err or "解析失败", {"job": str(jid)})


@router.post("/worlds/{w}/import/{job}/parse")
async def import_parse(w: uuid.UUID, job: uuid.UUID, c: AsyncConnection = Depends(conn), p: Principal = Depends(principal)):
    """不等 cron，立即解析排队中的导入任务；已经在解析或解析完的原样返回。"""
    await require_role(c, w, "editor")
    j = await _job(c, job, "import", w)
    if j["created_by"] != p.user_id:
        raise ApiError(403, "forbidden", "只有上传的人能继续这个导入任务")
    if j["status"] == "queued":
        await _parse_now(c, job, p)
    return _pub(await _job(c, job, "import", w))


@router.get("/worlds/{w}/import/{job}")
async def import_preview(w: uuid.UUID, job: uuid.UUID, status: str | None = None, limit: int = Query(500, ge=1, le=2000), offset: int = 0,
                         c: AsyncConnection = Depends(conn)):
    await require_role(c, w, "editor")
    j = await _job(c, job, "import", w)
    if j["status"] != "done" or not j["result_key"]:
        return {"job": _pub(j), "preview": None}
    data = json.loads(storage.get(j["result_key"]))
    pv = await importer.preview(c, w, data)
    items = [i for i in pv["items"] if status is None or i["status"] == status]
    pv["items"] = items[offset:offset + limit]
    return {"job": _pub(j), "preview": pv}


class CommitIn(BaseModel):
    default: Literal["auto", "create", "merge", "skip"] = "auto"
    actions: dict[str, Any] = {}          # {"3": "skip", "5": {"action": "merge", "fields": ["attrs.灵根"], "version": 4}}
    book: uuid.UUID | None = None         # 给了就按"第 N 章"锚点写 appearance
    relations: bool = True


@router.post("/worlds/{w}/import/{job}/commit")
async def import_commit(w: uuid.UUID, job: uuid.UUID, body: CommitIn, request: Request, c: AsyncConnection = Depends(conn),
                        p: Principal = Depends(principal)):
    await require_role(c, w, "editor")
    j = await _job(c, job, "import", w)
    if j["status"] != "done" or not j["result_key"]:
        raise ApiError(409, "invalid_state", "导入任务还没有解析完成")
    async with db.tx("app", p.user_id) as cc:       # 防重复提交：抢到标记的人才能写
        got = await db.scalar(cc, "SELECT job_import_mark(:j, 'claim')", j=job)
    if not got:
        raise ApiError(409, "invalid_state", "这个导入任务已经提交过或正在提交")
    data = json.loads(storage.get(j["result_key"]))
    try:
        async with db.tx("app", p.user_id) as c2:      # 一个事务写入；出错整批回滚
            res = await importer.commit(c2, w, data, body.actions, body.default, body.book, body.relations)
            await _audit(c2, "import.commit", f"{w}:{job}", request)
    except BaseException:
        async with db.tx("app", p.user_id) as cc:
            await db.execute(cc, "SELECT job_import_mark(:j, 'release')", j=job)
        raise
    async with db.tx("app", p.user_id) as cc:
        await db.execute(cc, "SELECT job_import_mark(:j, 'finish', CAST(:r AS jsonb))", j=job, r={**res, "by": str(p.user_id)})
    return res


# ---------------- 导出 ----------------
class ExportIn(BaseModel):
    format: Literal["markdown", "json", "csv", "xlsx", "graphml", "cypher"]
    book: uuid.UUID | None = None


@router.post("/worlds/{w}/export")
async def create_export(w: uuid.UUID, body: ExportIn, request: Request, c: AsyncConnection = Depends(conn),
                        p: Principal = Depends(principal)):
    await require_role(c, w, "editor")
    if body.book and not await db.scalar(c, "SELECT 1 FROM book WHERE id = :b AND world_id = :w AND deleted_at IS NULL", b=body.book, w=w):
        raise not_found("书")
    rate_limit(f"export:{p.user_id}", get_settings().export_rate_per_hour, 3600.0)
    n = await db.scalar(c, "SELECT count(*) FROM entity WHERE world_id = :w AND deleted_at IS NULL", w=w)
    jid = uuid.uuid4()
    async with db.tx("app", p.user_id) as c2:
        await db.execute(c2, "INSERT INTO job (id, world_id, kind, params, created_by) VALUES (:id, :w, 'export', CAST(:p AS jsonb), :u)",
                         id=jid, w=w, p={"format": body.format, "book": str(body.book) if body.book else None}, u=p.user_id)
        await _audit(c2, "export.create", f"{w}:{jid}:{body.format}", request)
    if n <= exporter.SYNC_LIMIT:
        await exporter.process_export_job(jid, p.user_id)
    return _pub(await _job(c, jid))


# ---------------- 任务 ----------------
@router.get("/jobs")
async def list_jobs(world: uuid.UUID | None = None, kind: str | None = None, limit: int = Query(50, ge=1, le=500),
                    c: AsyncConnection = Depends(conn)):
    return await db.rows(c, f"""SELECT {JOB_COLS} FROM job WHERE (CAST(:w AS uuid) IS NULL OR world_id = :w)
                                  AND (CAST(:k AS text) IS NULL OR kind = :k) ORDER BY created_at DESC, id LIMIT :lim""", w=world, k=kind, lim=limit)


@router.get("/jobs/{job}")
async def get_job(job: uuid.UUID, c: AsyncConnection = Depends(conn)):
    return _pub(await _job(c, job))


@router.get("/jobs/{job}/download")
async def download(job: uuid.UUID, c: AsyncConnection = Depends(conn)):
    j = await _job(c, job, "export")
    # H4：下载前确认调用者仍是该世界成员（被移除后任务已被作废；这里再核一次）
    if not j["world_id"] or not await db.scalar(c, "SELECT 1 FROM world_member WHERE world_id = :w AND user_id = app_uid()", w=j["world_id"]):
        raise not_found("任务")
    if j["status"] != "done" or not j["result_key"] or not storage.exists(j["result_key"]):
        raise ApiError(409, "invalid_state", "导出文件还没有生成或已过期")
    if j["expires_at"] and await db.scalar(c, "SELECT :e < now()", e=j["expires_at"]):
        raise ApiError(410, "expired", "导出文件已过期，请重新导出")
    name = (j["params"] or {}).get("filename", f"export-{job}.bin")
    ctype = next((v[1] for v in exporter.FORMATS.values() if name.endswith("." + v[0])), "application/octet-stream")
    return StreamingResponse(storage.stream(j["result_key"]), media_type=ctype,
                             headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}", "Cache-Control": "no-store"})
