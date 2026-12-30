"""FastAPI 入口。app/routers/ 下每个模块导出 `router`，这里自动挂到 /api/v1。"""
from __future__ import annotations

import importlib
import logging
import pkgutil
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from . import db, errors
from .routers import auth as auth_router
from .version import VERSION

log = logging.getLogger("novelgraph")


@asynccontextmanager
async def lifespan(app: FastAPI):
    if not await auth_router.initialized():
        tok = auth_router.ensure_setup_token()
        log.warning("系统尚未初始化。一次性初始化令牌：%s（也写在 setup-token 文件里）", tok)
    yield
    await db.dispose_all()


app = FastAPI(title="NovelGraph", version=VERSION, lifespan=lifespan,
              docs_url="/api/docs", openapi_url="/api/openapi.json", redoc_url=None)
errors.install(app)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    resp = await call_next(request)
    # 6.3：CSP；页面不连任何本机端口
    resp.headers.setdefault("Content-Security-Policy",
                            "default-src 'self'; script-src 'self' 'wasm-unsafe-eval'; style-src 'self' 'unsafe-inline'; "
                            "img-src 'self' data: blob:; connect-src 'self'; object-src 'none'; frame-ancestors 'none'")
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("Referrer-Policy", "same-origin")
    if request.url.path.startswith("/api/"):
        resp.headers.setdefault("Cache-Control", "no-store")
    return resp


for m in pkgutil.iter_modules([__import__("os").path.dirname(__file__) + "/routers"]):
    mod = importlib.import_module(f"app.routers.{m.name}")
    if hasattr(mod, "router"):
        app.include_router(mod.router, prefix="/api/v1")


@app.get("/api/health")
async def health():
    from sqlalchemy import text
    try:
        async with db.tx("auth") as c:
            await c.execute(text("SELECT 1"))
        return {"status": "ok"}
    except Exception as e:  # noqa: BLE001
        return JSONResponse({"status": "db_down", "error": type(e).__name__}, status_code=503)
