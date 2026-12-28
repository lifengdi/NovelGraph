"""规则与违规（5.6）。规则的增删改只有 owner；检查和处理违规 editor。"""
from __future__ import annotations

import uuid
from typing import Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncConnection

from .. import db
from ..deps import conn, require_role
from ..errors import bad_request, not_found
from ..services import rules_engine as eng

router = APIRouter(tags=["rules"])

RULE_COLS = "id, world_id, template, params, severity, enabled, note"


class RuleIn(BaseModel):
    template: str
    params: dict = {}
    severity: Literal["error", "warn", "info"] = "warn"
    enabled: bool = True
    note: str | None = None


class RulePatch(BaseModel):
    params: dict | None = None
    severity: Literal["error", "warn", "info"] | None = None
    enabled: bool | None = None
    note: str | None = None


@router.get("/worlds/{w}/rules/templates")
async def templates(w: uuid.UUID, c: AsyncConnection = Depends(conn)):
    await require_role(c, w, "viewer")
    return [{"template": k, "default_params": v, "applies_to": sorted(eng.RELEVANT[k])} for k, v in eng.TEMPLATES.items()]


@router.get("/worlds/{w}/rules")
async def list_rules(w: uuid.UUID, c: AsyncConnection = Depends(conn)):
    await require_role(c, w, "viewer")
    return await db.rows(c, f"SELECT {RULE_COLS} FROM rule WHERE world_id = :w OR world_id IS NULL ORDER BY template, id", w=w)


@router.post("/worlds/{w}/rules")
async def create_rule(w: uuid.UUID, body: RuleIn, c: AsyncConnection = Depends(conn)):
    await require_role(c, w, "owner")
    if body.template not in eng.CHECKS:
        raise bad_request("未知的规则模板", template=body.template, allowed=list(eng.CHECKS))
    return await db.one(c, f"""INSERT INTO rule (id, world_id, template, params, severity, enabled, note)
                               VALUES (:id, :w, :t, CAST(:p AS jsonb), :s, :e, :n) RETURNING {RULE_COLS}""",
                        id=uuid.uuid4(), w=w, t=body.template, p=body.params, s=body.severity, e=body.enabled, n=body.note)


@router.put("/worlds/{w}/rules/{rid}")
async def update_rule(w: uuid.UUID, rid: uuid.UUID, body: RulePatch, c: AsyncConnection = Depends(conn)):
    await require_role(c, w, "owner")
    sets, params = [], {"w": w, "id": rid}
    for k, v in body.model_dump(exclude_unset=True).items():
        sets.append(f"{k} = CAST(:{k} AS jsonb)" if k == "params" else f"{k} = :{k}")
        params[k] = v
    if not sets:
        row = await db.one(c, f"SELECT {RULE_COLS} FROM rule WHERE id = :id AND world_id = :w", **params)
    else:
        row = await db.one(c, f"UPDATE rule SET {', '.join(sets)} WHERE id = :id AND world_id = :w RETURNING {RULE_COLS}", **params)
    if not row:
        raise not_found("规则")
    return row


@router.delete("/worlds/{w}/rules/{rid}")
async def delete_rule(w: uuid.UUID, rid: uuid.UUID, c: AsyncConnection = Depends(conn)):
    await require_role(c, w, "owner")
    if not await db.scalar(c, "SELECT 1 FROM rule WHERE id = :id AND world_id = :w", id=rid, w=w):
        raise not_found("规则")
    await db.execute(c, "DELETE FROM rule_violation WHERE rule_id = :id", id=rid)   # 外键：违规记录跟着规则走
    await db.execute(c, "DELETE FROM rule WHERE id = :id AND world_id = :w", id=rid, w=w)
    return {"ok": True}


@router.post("/worlds/{w}/rules/run")
async def run(w: uuid.UUID, c: AsyncConnection = Depends(conn)):
    await require_role(c, w, "editor")
    r = await eng.run_all(c, w)
    return {"new": r.new, "fixed": r.fixed, "by_rule": r.by_rule, "ran": r.ran, "errors": r.errors}


class CheckIn(BaseModel):
    kind: Literal["entity", "entity_state", "relation", "event", "chapter", "foreshadow"]
    ids: list[uuid.UUID] = Field(min_length=1, max_length=500)


@router.post("/worlds/{w}/rules/check")
async def check(w: uuid.UUID, body: CheckIn, c: AsyncConnection = Depends(conn)):
    await require_role(c, w, "editor")
    scope = await eng._scope_for(c, w, body.kind, body.ids)
    r = await eng.run_rules(c, w, scope, body.kind)
    return {"new": r.new, "by_rule": r.by_rule, "ran": r.ran, "errors": r.errors}


@router.get("/worlds/{w}/violations")
async def violations(w: uuid.UUID, status: Literal["open", "ignored", "fixed"] | None = None,
                     severity: Literal["error", "warn", "info"] | None = None,
                     limit: int = Query(100, ge=1, le=500), after: int | None = None, c: AsyncConnection = Depends(conn)):
    """subjects：把 subject_ids 解析成 [{id, kind, name}]（entity / foreshadow），前端据此跳转。"""
    await require_role(c, w, "viewer")
    rs = await db.rows(c, """SELECT v.id, v.rule_id, r.template, r.severity, v.subject_ids, v.message, v.status, v.found_at
                               FROM rule_violation v JOIN rule r ON r.id = v.rule_id
                              WHERE v.world_id = :w AND (CAST(:s AS text) IS NULL OR v.status = :s)
                                AND (CAST(:sev AS text) IS NULL OR r.severity = :sev)
                                AND (CAST(:after AS bigint) IS NULL OR v.id > :after)
                              ORDER BY v.id LIMIT :lim""", w=w, s=status, sev=severity, after=after, lim=limit)
    ids = sorted({i for r in rs for i in (r["subject_ids"] or [])}, key=str)
    names: dict[str, dict] = {}
    if ids:
        arr = "ARRAY(SELECT CAST(jsonb_array_elements_text(CAST(:ids AS jsonb)) AS uuid))"
        for kind, sql in (("entity", f"SELECT id, name, type FROM entity WHERE world_id = :w AND id = ANY({arr})"),
                          ("foreshadow", f"SELECT id, title AS name, NULL AS type FROM foreshadow WHERE world_id = :w AND id = ANY({arr})")):
            for x in await db.rows(c, sql, w=w, ids=[str(i) for i in ids]):
                names[str(x["id"])] = {"id": str(x["id"]), "kind": kind, "name": x["name"], "type": x["type"]}
    for r in rs:
        r["subjects"] = [names.get(str(i), {"id": str(i), "kind": "unknown", "name": None, "type": None}) for i in (r["subject_ids"] or [])]
    return rs


async def _set_status(c, w, vid, frm: list[str], to: str):
    row = await db.one(c, """UPDATE rule_violation SET status = :to WHERE id = :id AND world_id = :w AND status = ANY(CAST(:frm AS text[]))
                             RETURNING id, status""", id=vid, w=w, to=to, frm="{" + ",".join(frm) + "}")
    if not row:
        raise not_found("违规记录")
    return row


@router.post("/worlds/{w}/violations/{vid}/ignore")
async def ignore(w: uuid.UUID, vid: int, c: AsyncConnection = Depends(conn)):
    await require_role(c, w, "editor")
    return await _set_status(c, w, vid, ["open", "fixed"], "ignored")


@router.post("/worlds/{w}/violations/{vid}/reopen")
async def reopen(w: uuid.UUID, vid: int, c: AsyncConnection = Depends(conn)):
    await require_role(c, w, "editor")
    return await _set_status(c, w, vid, ["ignored", "fixed"], "open")
