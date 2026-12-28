"""任务执行器：一次一个任务；问答抢占批量；20 秒心跳；夜间时段与内存压力规则。"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, time as dtime

import httpx
import psutil

from .client import ApiClient, ApiError, LeaseLost
from .pipelines import BATCH_KINDS, HANDLERS, INTERACTIVE_KINDS
from .pipelines.common import TaskCtx
from .pipelines.registry import PAUSE_ON_PRESSURE

log = logging.getLogger("novelgraph.runner")


def parse_window(s: str) -> tuple[dtime, dtime] | None:
    if not s:
        return None
    a, b = s.split("-")
    return dtime.fromisoformat(a.strip()), dtime.fromisoformat(b.strip())


def in_window(win: tuple[dtime, dtime] | None, now: datetime) -> bool:
    if not win:
        return True
    a, b = win
    t = now.time()
    return a <= t < b if a <= b else (t >= a or t < b)


def memory_pressure() -> bool:
    return psutil.virtual_memory().available / psutil.virtual_memory().total < 0.15


class _Current:
    def __init__(self, task: dict):
        self.task = task
        self.handle: asyncio.Task | None = None
        self.preempt: str | None = None
        self.lost = False


class Runner:
    def __init__(self, cfg, api: ApiClient, ollama, keys, vdb, ws=None, worlds: dict | None = None, refresh_world=None,
                 hb_interval: float = 20, idle_poll: float = 30, mem_fn=memory_pressure, now_fn=datetime.now):
        self.cfg, self.api, self.ollama, self.keys, self.vdb, self.ws = cfg, api, ollama, keys, vdb, ws
        self.worlds = worlds if worlds is not None else {}
        self.refresh_world = refresh_world
        self.hb_interval, self.idle_poll = hb_interval, idle_poll
        self.mem_fn, self.now_fn = mem_fn, now_fn
        self.wake = asyncio.Event()
        self.current: _Current | None = None
        self.rotating: set[str] = set()
        self.stopped = False
        self.done_ids: list[int] = []

    @property
    def busy(self) -> bool:
        return self.current is not None

    # ---------- 来自网关 ----------
    async def on_ws(self, msg: dict) -> None:
        t = msg.get("type")
        if t == "task_available":
            if msg.get("kind") in INTERACTIVE_KINDS and self.current and self.current.task["kind"] not in INTERACTIVE_KINDS:
                self._preempt(self.current, "interactive")
            self.wake.set()
        elif t == "key_rotated":
            w = msg["world_id"]
            self.rotating.add(w)
            asyncio.create_task(self._on_rotated(w))
        elif t == "revoked":
            self.stop()

    async def _on_rotated(self, world_id: str) -> None:
        try:
            self.vdb.delete_world(world_id)  # 旧密钥下建的索引作废，之后由 embed_body 任务重建
            if self.refresh_world:
                await self.refresh_world(world_id)
        except Exception:
            log.exception("refresh after key_rotated failed for %s", world_id)
            return  # 保持 rotating：没有新密钥就不领该世界的任务
        self.rotating.discard(world_id)
        self.wake.set()

    def stop(self) -> None:
        self.stopped = True
        self.wake.set()
        if self.current and self.current.handle:
            self.current.handle.cancel()

    # ---------- 规则 ----------
    def allowed_kinds(self) -> list[str]:
        kinds = set(HANDLERS)
        if not in_window(parse_window(self.cfg.night_window), self.now_fn()):
            kinds -= BATCH_KINDS
        if self.mem_fn():
            kinds -= PAUSE_ON_PRESSURE
        return sorted(kinds)

    def _preempt(self, cur: _Current, why: str) -> None:
        if cur.preempt is None and cur.handle and not cur.handle.done():
            cur.preempt = why
            cur.handle.cancel()

    # ---------- 主循环 ----------
    async def run(self) -> None:
        while not self.stopped:
            self.wake.clear()
            kinds = self.allowed_kinds()
            task = None
            try:
                task = await self.api.claim(kinds)
            except (ApiError, httpx.HTTPError) as e:
                log.warning("claim failed: %s", e)
                await self._sleep(5)
                continue
            if not task:
                await self._sleep(self.idle_poll)
                continue
            if task["world_id"] in self.rotating:
                await self._safe_yield(task)
                await self._sleep(2)
                continue
            await self.execute(task)

    async def _sleep(self, secs: float) -> None:
        try:
            await asyncio.wait_for(self.wake.wait(), secs)
        except asyncio.TimeoutError:
            pass

    async def _safe_yield(self, task: dict) -> None:
        try:
            await self.api.yield_task(task["id"], task["attempt"])
        except (ApiError, httpx.HTTPError) as e:
            log.warning("yield %s failed: %s", task["id"], e)

    async def execute(self, task: dict) -> None:
        handler = HANDLERS.get(task["kind"])
        tid, attempt = task["id"], task["attempt"]
        if not handler:
            await self._complete(tid, attempt, False, f"unsupported kind {task['kind']}")
            return
        ctx = TaskCtx(task=task, cfg=self.cfg, api=self.api, ollama=self.ollama, keys=self.keys, ws=self.ws, vdb=self.vdb,
                      worlds=self.worlds)
        cur = self.current = _Current(task)
        cur.handle = asyncio.create_task(handler(ctx))
        hb = asyncio.create_task(self._heartbeat(cur))
        try:
            await asyncio.wait({cur.handle})
        except asyncio.CancelledError:
            cur.handle.cancel()
            raise
        finally:
            hb.cancel()
            self.current = None
        h = cur.handle
        if cur.lost:
            log.warning("task %s: lease lost, abandoned", tid)
        elif h.cancelled():
            if cur.preempt:
                log.info("task %s preempted (%s)", tid, cur.preempt)
                await self._safe_yield(task)
            else:
                log.info("task %s cancelled", tid)
        elif h.exception() is not None:
            e = h.exception()
            if isinstance(e, LeaseLost):
                log.warning("task %s: lease lost during call, abandoned", tid)
            else:
                log.warning("task %s failed: %r", tid, e)
                await self._complete(tid, attempt, False, f"{type(e).__name__}: {e}")
        else:
            await self._complete(tid, attempt, True)
            self.done_ids.append(tid)

    async def _complete(self, tid: int, attempt: int, ok: bool, error: str | None = None) -> None:
        try:
            await self.api.complete(tid, attempt, ok, error)
        except LeaseLost:
            log.warning("task %s: complete rejected (lease lost)", tid)
        except (ApiError, httpx.HTTPError) as e:
            log.warning("task %s: complete failed: %s", tid, e)

    async def _heartbeat(self, cur: _Current) -> None:
        t = cur.task
        while True:
            await asyncio.sleep(self.hb_interval)
            try:
                await self.api.heartbeat(t["id"], t["attempt"])
            except LeaseLost:
                cur.lost = True
                if cur.handle:
                    cur.handle.cancel()
                return
            except (ApiError, httpx.HTTPError) as e:
                log.warning("heartbeat error (will retry): %s", e)
            if t["kind"] in PAUSE_ON_PRESSURE and self.mem_fn():
                self._preempt(cur, "memory")
                return
