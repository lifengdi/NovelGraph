"""统一错误格式 {"code", "message", "details"}（5.2），并把数据库错误码映射成 HTTP 状态。"""
from __future__ import annotations

from typing import Any

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import DBAPIError


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, details: dict[str, Any] | None = None):
        super().__init__(message)
        self.status, self.code, self.message, self.details = status, code, message, details or {}


def not_found(what: str = "对象") -> ApiError:
    return ApiError(404, "not_found", f"{what}不存在或无权访问")


def conflict(current: Any = None, message: str = "版本冲突，数据已被别人修改") -> ApiError:
    return ApiError(409, "version_conflict", message, {"current": current})


def forbidden(message: str = "没有权限") -> ApiError:
    return ApiError(403, "forbidden", message)


def bad_request(message: str, **details: Any) -> ApiError:
    return ApiError(422, "invalid", message, details)


# SQLSTATE → (HTTP, code)
_PG = {
    "42501": (403, "forbidden"),            # 权限不足、RLS 拒绝
    "40001": (409, "key_version"),          # 密钥版本不对
    "55000": (409, "invalid_state"),
    "55006": (409, "locked"),
    "23505": (409, "duplicate"),
    "23P01": (409, "overlap"),              # 排他约束
    "23503": (422, "foreign_key"),
    "23514": (422, "check_violation"),
    "23502": (422, "not_null"),
    "22023": (422, "invalid_value"),
    "22P02": (422, "invalid_value"),
    "02000": (404, "not_found"),
    "P0001": (422, "rejected"),
}


def _pg_error(exc: DBAPIError) -> ApiError:
    orig = getattr(exc, "orig", None)
    state = getattr(orig, "sqlstate", None) or ""
    diag = getattr(orig, "diag", None)
    msg = (getattr(diag, "message_primary", None) or str(orig or exc)).strip()
    status, code = _PG.get(state, (500, "db_error"))
    if state.startswith("42") and state != "42501":
        status, code = 500, "db_error"
    return ApiError(status, code, msg if status < 500 else "数据库错误", {"sqlstate": state})


def install(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def _api(_: Request, e: ApiError):
        return JSONResponse(jsonable_encoder({"code": e.code, "message": e.message, "details": e.details}), status_code=e.status)

    @app.exception_handler(DBAPIError)
    async def _db(_: Request, e: DBAPIError):
        a = _pg_error(e)
        return JSONResponse({"code": a.code, "message": a.message, "details": a.details}, status_code=a.status)

    @app.exception_handler(RequestValidationError)
    async def _val(_: Request, e: RequestValidationError):
        return JSONResponse({"code": "invalid", "message": "参数不合法", "details": {"errors": jsonable_encoder(e.errors())}},
                            status_code=422)
