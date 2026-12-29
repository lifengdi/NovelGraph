"""地图：地图层 map_layer（底图存对象存储）、子图、要素 map_feature。底图下载经鉴权流式返回。"""
from __future__ import annotations

import io
import uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends, File, Form, Header, Query, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncConnection

from .. import crud, db, storage
from ..deps import conn, require_role, version_header, world_role
from ..errors import ApiError, bad_request, not_found

router = APIRouter(tags=["maps"])

MAX_BYTES = 20 * 1024 * 1024
MAX_PIXELS = 100_000_000
FORMATS = {"PNG": ("png", "image/png"), "JPEG": ("jpg", "image/jpeg"), "WEBP": ("webp", "image/webp")}

LAYER_COLS = ["id", "world_id", "name", "image_key", "width", "height", "parent_id", "version", "deleted_at"]
LAYER = crud.Resource("map_layer", ["name", "parent_id"], read_cols=LAYER_COLS, label="地图", order_by="name")
FEAT_COLS = ["id", "world_id", "layer_id", "entity_id", "kind", "coords", "chapters", "book_id", "style", "name", "label_pos",
             "version", "deleted_at"]
FEATURE = crud.Resource("map_feature", ["layer_id", "entity_id", "kind", "coords", "chapters", "book_id", "style", "name", "label_pos"],
                        read_cols=FEAT_COLS, label="地图要素", order_by="id")


def _layer_out(r: dict) -> dict:
    r = dict(r)
    has = bool(r.pop("image_key", None))
    r["has_image"] = has       # 没有底图 = 空白画布（以后可以再上传）
    r["image_url"] = f"/api/v1/worlds/{r['world_id']}/maps/{r['id']}/image" if has else None
    return r


def inspect_image(data: bytes) -> tuple[int, int, str, str]:
    """校验是图片且格式、大小合法，返回 (宽, 高, 扩展名, MIME)。"""
    if len(data) > MAX_BYTES:
        raise ApiError(413, "too_large", "底图不能超过 20 MB")
    if not data:
        raise bad_request("文件是空的")
    from PIL import Image, UnidentifiedImageError
    try:
        img = Image.open(io.BytesIO(data))
        fmt = img.format
        w, h = img.size
        if fmt not in FORMATS:
            raise bad_request("底图只支持 PNG、JPEG、WebP")
        if w * h > MAX_PIXELS:
            raise bad_request("图片像素太多（上限 1 亿像素）")
        img.verify()
    except (UnidentifiedImageError, OSError, SyntaxError, Image.DecompressionBombError):
        raise bad_request("不是有效的图片文件")
    return w, h, *FORMATS[fmt]


async def _read_upload(f: UploadFile) -> bytes:
    data = await f.read(MAX_BYTES + 1)
    return data


async def _parent_ok(c: AsyncConnection, w: uuid.UUID, parent: uuid.UUID | None, self_id: uuid.UUID | None = None) -> None:
    if parent is None:
        return
    if self_id and parent == self_id:
        raise bad_request("地图不能是自己的子图")
    seen, cur = set(), parent
    while cur:
        if cur in seen or cur == self_id:
            raise bad_request("子图关系不能成环")
        seen.add(cur)
        r = await db.one(c, "SELECT parent_id FROM map_layer WHERE id = :id AND world_id = :w AND deleted_at IS NULL", id=cur, w=w)
        if r is None:
            raise bad_request("上级地图不存在")
        cur = r["parent_id"]


@router.get("/worlds/{w}/maps")
async def list_maps(w: uuid.UUID, c: AsyncConnection = Depends(conn)):
    await world_role(c, w)
    rs = await db.rows(c, f"""SELECT {', '.join('l.' + x for x in LAYER_COLS)},
                                    (SELECT count(*) FROM map_feature f WHERE f.layer_id = l.id AND f.deleted_at IS NULL) AS n_features
                               FROM map_layer l WHERE l.world_id = :w AND l.deleted_at IS NULL ORDER BY l.name""", w=w)
    return [_layer_out(crud.norm(r)) for r in rs]


@router.post("/worlds/{w}/maps")
async def create_map(w: uuid.UUID, name: str = Form(..., min_length=1, max_length=100), parent_id: uuid.UUID | None = Form(None),
                     file: UploadFile | None = File(None), width: int = Form(2000, ge=200, le=20000),
                     height: int = Form(1400, ge=200, le=20000), c: AsyncConnection = Depends(conn)):
    """上传底图，或不传文件建一张空白画布（宽高按 width/height，默认 2000×1400 像素坐标）。"""
    await require_role(c, w, "editor")
    await _parent_ok(c, w, parent_id)
    lid = uuid.uuid4()
    if file is not None and file.filename:
        wd, ht, ext, _ = inspect_image(await _read_upload(file))
        await file.seek(0)
        data = await file.read()
        key = f"worlds/{w}/maps/{lid}.{ext}"
        storage.put(key, data)
    else:
        wd, ht, key = width, height, ""
    try:
        row = await db.one(c, f"""INSERT INTO map_layer (id, world_id, name, image_key, width, height, parent_id)
                                  VALUES (:id, :w, :n, :k, :wd, :ht, :p) RETURNING {', '.join(LAYER_COLS)}""",
                           id=lid, w=w, n=name, k=key, wd=wd, ht=ht, p=parent_id)
    except Exception:
        if key:
            storage.delete(key)
        raise
    return _layer_out(crud.norm(row))


@router.get("/worlds/{w}/maps/{lid}")
async def get_map(w: uuid.UUID, lid: uuid.UUID, c: AsyncConnection = Depends(conn)):
    await world_role(c, w)
    return _layer_out(await crud.get(c, LAYER, w, lid))


class LayerPatch(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=100)
    parent_id: uuid.UUID | None = None


@router.put("/worlds/{w}/maps/{lid}")
async def update_map(w: uuid.UUID, lid: uuid.UUID, body: LayerPatch, version: int = Depends(version_header),
                     c: AsyncConnection = Depends(conn)):
    await require_role(c, w, "editor")
    d = body.model_dump(exclude_unset=True)
    if d.get("name") is None:
        d.pop("name", None)
    if "parent_id" in d:
        await _parent_ok(c, w, d["parent_id"], lid)
    return _layer_out(await crud.update(c, LAYER, w, lid, version, d))


@router.put("/worlds/{w}/maps/{lid}/image")
async def replace_image(w: uuid.UUID, lid: uuid.UUID, file: UploadFile = File(...), version: int = Depends(version_header),
                        c: AsyncConnection = Depends(conn)):
    """换底图（宽高变了，已有要素的像素坐标由前端提示作者检查）。"""
    await require_role(c, w, "editor")
    cur = await crud.get(c, LAYER, w, lid)
    wd, ht, ext, _ = inspect_image(await _read_upload(file))
    await file.seek(0)
    data = await file.read()
    key = f"worlds/{w}/maps/{lid}.{ext}"
    storage.put(key, data)
    try:
        row = await db.one(c, f"UPDATE map_layer SET image_key = :k, width = :wd, height = :ht WHERE id = :id AND world_id = :w "
                              f"AND version = :v AND deleted_at IS NULL RETURNING {', '.join(LAYER_COLS)}", k=key, wd=wd, ht=ht, id=lid, w=w, v=version)
        if not row:
            raise crud.conflict(_layer_out(cur))
    except Exception:
        if key != cur["image_key"]:
            storage.delete(key)
        raise
    if cur["image_key"] != key:
        storage.delete(cur["image_key"])
    return _layer_out(crud.norm(row))


@router.get("/worlds/{w}/maps/{lid}/image")
async def download_image(w: uuid.UUID, lid: uuid.UUID, c: AsyncConnection = Depends(conn)):
    await world_role(c, w)
    row = await crud.get(c, LAYER, w, lid)
    key = row["image_key"]
    if not key or not storage.exists(key):
        raise not_found("底图文件")
    mime = {"png": "image/png", "jpg": "image/jpeg", "webp": "image/webp"}.get(key.rsplit(".", 1)[-1], "application/octet-stream")
    return StreamingResponse(storage.stream(key), media_type=mime,
                             headers={"Cache-Control": "private, max-age=300", "ETag": f'"{row["version"]}"'})


@router.delete("/worlds/{w}/maps/{lid}")
async def delete_map(w: uuid.UUID, lid: uuid.UUID, if_match: str | None = Header(None), c: AsyncConnection = Depends(conn)):
    await require_role(c, w, "editor")
    kids = await db.scalar(c, "SELECT count(*) FROM map_layer WHERE parent_id = :id AND deleted_at IS NULL", id=lid)
    if kids:
        raise ApiError(409, "in_use", f"还有 {kids} 张子图挂在这张地图下，先移走或删除", {"count": kids})
    await crud.soft_delete(c, LAYER, w, lid, crud.if_match(if_match))
    return {"ok": True}


@router.post("/worlds/{w}/maps/{lid}/restore")
async def restore_map(w: uuid.UUID, lid: uuid.UUID, c: AsyncConnection = Depends(conn)):
    await require_role(c, w, "editor")
    return _layer_out(await crud.restore(c, LAYER, w, lid))


# ---------------- 要素 ----------------
class FeatureIn(BaseModel):
    kind: Literal["point", "polyline", "polygon"]
    coords: list[Any]
    chapters: list[int | None] | None = None
    book_id: uuid.UUID | None = None
    style: dict[str, Any] = {}
    name: str | None = None
    label_pos: list[float] | None = None
    entity_id: uuid.UUID | None = None


class FeaturePatch(BaseModel):
    kind: Literal["point", "polyline", "polygon"] | None = None
    coords: list[Any] | None = None
    chapters: list[int | None] | None = None
    book_id: uuid.UUID | None = None
    style: dict[str, Any] | None = None
    name: str | None = None
    label_pos: list[float] | None = None
    entity_id: uuid.UUID | None = None
    layer_id: uuid.UUID | None = None


def _check_coords(kind: str, coords: list) -> None:
    def pt(p: Any) -> bool:
        return isinstance(p, (list, tuple)) and len(p) == 2 and all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in p)
    if kind == "point":
        ok = pt(coords) or (len(coords) == 1 and pt(coords[0]))
    else:
        need = 1 if kind == "polyline" else 3   # 路线可以只有起点（map_stop 建议也会产生单站路线）
        ok = len(coords) >= need and all(pt(p) for p in coords)
    if not ok:
        raise bad_request({"point": "点要素需要一个坐标 [x, y]", "polyline": "路线至少一个点 [[x,y],…]",
                           "polygon": "区域至少三个点 [[x,y],…]"}[kind])


async def _check_refs(c: AsyncConnection, w: uuid.UUID, d: dict) -> None:
    if d.get("entity_id") and not await db.scalar(c, "SELECT 1 FROM entity WHERE id = :e AND world_id = :w AND deleted_at IS NULL", e=d["entity_id"], w=w):
        raise bad_request("绑定的设定不存在")
    if d.get("book_id") and not await db.scalar(c, "SELECT 1 FROM book WHERE id = :b AND world_id = :w AND deleted_at IS NULL", b=d["book_id"], w=w):
        raise bad_request("书不存在")
    if d.get("chapters") is not None and not d.get("book_id"):
        raise bad_request("章节区间需要同时指定 book_id")


@router.get("/worlds/{w}/maps/{lid}/features")
async def list_features(w: uuid.UUID, lid: uuid.UUID, book: uuid.UUID | None = None, chapter: int | None = None,
                        entity: uuid.UUID | None = None, c: AsyncConnection = Depends(conn)):
    """chapter + book：路线按章节切片（chapters 为空表示不限章节）。"""
    await world_role(c, w)
    await crud.get(c, LAYER, w, lid)
    where, p = ["layer_id = :l", "world_id = :w", "deleted_at IS NULL"], {"l": lid, "w": w}
    if book:
        where.append("(book_id IS NULL OR book_id = :b)")
        p["b"] = book
        if chapter is not None:
            where.append("(chapters IS NULL OR book_id IS NULL OR chapters @> CAST(:n AS int))")
            p["n"] = chapter
    if entity:
        where.append("entity_id = :e")
        p["e"] = entity
    rs = await db.rows(c, f"SELECT {', '.join(FEAT_COLS)} FROM map_feature WHERE {' AND '.join(where)} ORDER BY id LIMIT 5000", **p)
    return [crud.norm(r) for r in rs]


@router.post("/worlds/{w}/maps/{lid}/features")
async def create_feature(w: uuid.UUID, lid: uuid.UUID, body: FeatureIn, c: AsyncConnection = Depends(conn)):
    await require_role(c, w, "editor")
    await crud.get(c, LAYER, w, lid)
    _check_coords(body.kind, body.coords)
    d = body.model_dump()
    await _check_refs(c, w, d)
    return await crud.create(c, FEATURE, w, {**d, "layer_id": lid})


@router.get("/worlds/{w}/map-features/{fid}")
async def get_feature(w: uuid.UUID, fid: uuid.UUID, c: AsyncConnection = Depends(conn)):
    await world_role(c, w)
    return await crud.get(c, FEATURE, w, fid)


@router.put("/worlds/{w}/map-features/{fid}")
async def update_feature(w: uuid.UUID, fid: uuid.UUID, body: FeaturePatch, version: int = Depends(version_header),
                         c: AsyncConnection = Depends(conn)):
    await require_role(c, w, "editor")
    cur = await crud.get(c, FEATURE, w, fid)
    d = body.model_dump(exclude_unset=True)
    for k in ("kind", "coords", "style", "layer_id"):
        if k in d and d[k] is None:
            d.pop(k)
    merged = {**cur, **d}
    _check_coords(merged["kind"], merged["coords"])
    await _check_refs(c, w, merged)
    if "layer_id" in d:
        await crud.get(c, LAYER, w, d["layer_id"])
    return await crud.update(c, FEATURE, w, fid, version, d)


@router.delete("/worlds/{w}/map-features/{fid}")
async def delete_feature(w: uuid.UUID, fid: uuid.UUID, if_match: str | None = Header(None), c: AsyncConnection = Depends(conn)):
    await require_role(c, w, "editor")
    await crud.soft_delete(c, FEATURE, w, fid, crud.if_match(if_match))
    return {"ok": True}


@router.post("/worlds/{w}/map-features/{fid}/restore")
async def restore_feature(w: uuid.UUID, fid: uuid.UUID, c: AsyncConnection = Depends(conn)):
    await require_role(c, w, "editor")
    cur = await crud.get(c, FEATURE, w, fid, include_deleted=True)
    if not await db.scalar(c, "SELECT 1 FROM map_layer WHERE id = :l AND deleted_at IS NULL", l=cur["layer_id"]):
        raise ApiError(409, "dependency_deleted", "要素所在的地图还在回收站里，先恢复地图")
    return await crud.restore(c, FEATURE, w, fid)
