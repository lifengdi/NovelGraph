"""到网关的出站 WebSocket：指数退避重连 1s → 60s。"""
from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable

import websockets

from . import __version__

log = logging.getLogger("novelgraph.ws")


def ws_url(server: str) -> str:
    s = server.rstrip("/")
    if s.startswith("https://"):
        s = "wss://" + s[8:]
    elif s.startswith("http://"):
        s = "ws://" + s[7:]
    return s + "/worker/ws"


class WorkerWS:
    def __init__(self, server: str, token: str, on_message: Callable[[dict], Awaitable[None]],
                 is_busy: Callable[[], bool] = lambda: False, backoff_max: float = 60, backoff_min: float = 1):
        self.url = ws_url(server)
        self.token = token
        self.on_message = on_message
        self.is_busy = is_busy
        self.backoff_min, self.backoff_max = backoff_min, backoff_max
        self.revoked = False
        self.connected = asyncio.Event()
        self._ws = None
        self._stop = False

    async def send(self, msg: dict) -> None:
        if self._ws is None:
            raise ConnectionError("websocket not connected")
        await self._ws.send(json.dumps(msg, ensure_ascii=False))

    def stop(self) -> None:
        self._stop = True
        if self._ws is not None:
            asyncio.ensure_future(self._ws.close())

    async def run(self) -> None:
        delay = self.backoff_min
        while not self._stop and not self.revoked:
            try:
                async with websockets.connect(self.url, additional_headers={"Authorization": f"Bearer {self.token}"},
                                              ping_interval=None, max_size=8 * 2**20) as ws:
                    self._ws = ws
                    delay = self.backoff_min
                    await self.send({"type": "hello", "version": __version__, "busy": self.is_busy()})
                    self.connected.set()
                    async for raw in ws:
                        try:
                            msg = json.loads(raw)
                        except ValueError:
                            continue
                        t = msg.get("type")
                        if t == "ping":
                            await self.send({"type": "pong"})
                            continue
                        if t == "revoked":
                            self.revoked = True
                        await self.on_message(msg)
                        if self.revoked:
                            await ws.close()
                            break
            except (OSError, websockets.WebSocketException) as e:
                log.warning("ws disconnected: %s", e)
            finally:
                self._ws = None
                self.connected.clear()
            if self._stop or self.revoked:
                break
            await asyncio.sleep(delay)
            delay = min(delay * 2, self.backoff_max)
