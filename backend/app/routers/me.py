"""个人设置 user_setting（16.2）：资料 profile、偏好 prefs、通知偏好 notify。"""
from __future__ import annotations

import json
from typing import Any, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncConnection

from .. import db
from ..deps import conn
from ..errors import bad_request

router = APIRouter(tags=["me"])

DEFAULTS: dict[str, dict[str, Any]] = {
    "profile": {"nickname": "", "avatar": None},
    "prefs": {"theme": "auto", "editor_font_size": 16, "line_width": 720, "autosave_seconds": 180, "default_page": "home", "shortcuts": {}},
    # 16.7：默认开关
    "notify": {"ai_task": True, "sync_review": True, "rule_error": True, "member_join": True, "backup_fail": True,
               "foreshadow_due": False, "webhook_url": None},
}
MAX_BYTES = 16 * 1024


class Profile(BaseModel):
    model_config = ConfigDict(extra="forbid")
    nickname: str | None = Field(None, max_length=40)
    avatar: str | None = Field(None, max_length=500)


class Prefs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    theme: Literal["light", "dark", "auto"] | None = None
    editor_font_size: int | None = Field(None, ge=10, le=40)
    line_width: int | None = Field(None, ge=400, le=1600)
    autosave_seconds: int | None = Field(None, ge=30, le=900)
    default_page: str | None = Field(None, max_length=40)
    shortcuts: dict[str, str] | None = None
    no_encryption: bool | None = None      # 用户选择"暂不启用正文加密"：不设加密口令，只能建不加密的世界


class Notify(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ai_task: bool | None = None
    sync_review: bool | None = None
    rule_error: bool | None = None
    member_join: bool | None = None
    backup_fail: bool | None = None
    foreshadow_due: bool | None = None
    webhook_url: str | None = Field(None, max_length=500)


class SettingsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    profile: Profile | None = None
    prefs: Prefs | None = None
    notify: Notify | None = None


async def _load(c: AsyncConnection) -> dict:
    r = await db.one(c, "SELECT profile, prefs, notify, updated_at FROM user_setting WHERE user_id = app_uid()")
    out = {k: {**DEFAULTS[k], **((r or {}).get(k) or {})} for k in DEFAULTS}
    out["updated_at"] = r["updated_at"] if r else None
    return out


@router.get("/me/settings")
async def get_settings_(c: AsyncConnection = Depends(conn)):
    return await _load(c)


@router.put("/me/settings")
async def put_settings(body: SettingsIn, c: AsyncConnection = Depends(conn)):
    """按分区合并：只传要改的键；设为 null 的键恢复默认值。"""
    cur = await db.one(c, "SELECT profile, prefs, notify FROM user_setting WHERE user_id = app_uid() FOR UPDATE") or {}
    new = {k: dict(cur.get(k) or {}) for k in DEFAULTS}
    for sec in DEFAULTS:
        part = getattr(body, sec)
        if part is None:
            continue
        for k in part.model_fields_set:
            v = getattr(part, k)
            if v is None:
                new[sec].pop(k, None)
            else:
                new[sec][k] = v
    if len(json.dumps(new, ensure_ascii=False)) > MAX_BYTES:
        raise bad_request("设置内容太大")
    await db.execute(c, """INSERT INTO user_setting (user_id, profile, prefs, notify, updated_at)
                           VALUES (app_uid(), CAST(:p AS jsonb), CAST(:q AS jsonb), CAST(:n AS jsonb), now())
                           ON CONFLICT (user_id) DO UPDATE SET profile = EXCLUDED.profile, prefs = EXCLUDED.prefs,
                              notify = EXCLUDED.notify, updated_at = now()""",
                     p=new["profile"], q=new["prefs"], n=new["notify"])
    return await _load(c)
