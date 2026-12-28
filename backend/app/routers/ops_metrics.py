"""Prometheus 指标（12 节）：任务队列长度（按状态）、待审核建议数、最近 5 分钟登录失败数。

访问控制：管理员会话，或 `Authorization: Bearer <METRICS_TOKEN>`（配置了才可用），或来自本机回环地址的请求（同机 Prometheus / Caddy 内网抓取）。
读数用 novel_backup（只读维护身份，跨世界汇总；Web 进程不用 novel_cron）；只读聚合，不返回任何对象内容。
"""
from __future__ import annotations

import hmac

from fastapi import APIRouter, Request
from fastapi.responses import PlainTextResponse

from .. import db
from ..config import get_settings
from ..deps import load_session
from ..errors import ApiError

router = APIRouter(tags=["ops"])

STATUSES = ["queued", "running", "done", "failed", "dead", "cancelled"]


async def _allowed(request: Request) -> bool:
    tok = get_settings().metrics_token
    got = request.headers.get("authorization", "")
    if tok and got.lower().startswith("bearer ") and hmac.compare_digest(got[7:].strip(), tok):
        return True
    if request.client and request.client.host in ("127.0.0.1", "::1") and "x-forwarded-for" not in request.headers:
        return True
    p = await load_session(request)
    return bool(p and p.is_admin and p.stage == "full")


@router.get("/metrics", response_class=PlainTextResponse)
async def metrics(request: Request):
    if not await _allowed(request):
        raise ApiError(403, "forbidden", "没有权限读取指标")
    async with db.tx("backup") as c:
        q = {r["status"]: r["n"] for r in await db.rows(c, "SELECT status, count(*) AS n FROM ai_task GROUP BY status")}
        jobs = {(r["kind"], r["status"]): r["n"] for r in await db.rows(c, "SELECT kind, status, count(*) AS n FROM job GROUP BY kind, status")}
        pending = await db.scalar(c, "SELECT count(*) FROM ai_suggestion WHERE status = 'pending'")
        fails = await db.scalar(c, "SELECT count(*) FROM login_attempt WHERE NOT success AND at > now() - interval '5 minutes' AND key LIKE 'ip:%'")
    out = ["# HELP novelgraph_task_queue_length AI 任务数，按状态", "# TYPE novelgraph_task_queue_length gauge"]
    out += [f'novelgraph_task_queue_length{{status="{s}"}} {q.get(s, 0)}' for s in STATUSES]
    out += ["# HELP novelgraph_job_count 导入/导出/备份等任务数，按类型和状态", "# TYPE novelgraph_job_count gauge"]
    out += [f'novelgraph_job_count{{kind="{k}",status="{s}"}} {n}' for (k, s), n in sorted(jobs.items())]
    out += ["# HELP novelgraph_suggestions_pending 待审核的 AI 建议数", "# TYPE novelgraph_suggestions_pending gauge",
            f"novelgraph_suggestions_pending {pending}",
            "# HELP novelgraph_login_failures_5m 最近 5 分钟登录失败次数（按 IP 计）", "# TYPE novelgraph_login_failures_5m gauge",
            f"novelgraph_login_failures_5m {fails}"]
    return "\n".join(out) + "\n"
