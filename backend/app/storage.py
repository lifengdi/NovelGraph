"""对象存储（一期：本地目录）。key 形如 worlds/<w>/exports/<job>.zip；以后换 S3 时保持这组函数不变。"""
from __future__ import annotations

import shutil
from pathlib import Path
from typing import Iterator

from .config import get_settings


def _root() -> Path:
    p = Path(get_settings().object_store_dir).resolve()
    p.mkdir(parents=True, exist_ok=True)
    return p


def _path(key: str) -> Path:
    if not key or key.startswith("/") or ".." in key.split("/"):
        raise ValueError(f"bad object key: {key!r}")
    p = (_root() / key).resolve()
    if _root() not in p.parents:
        raise ValueError(f"bad object key: {key!r}")
    return p


def put(key: str, data: bytes) -> int:
    p = _path(key)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_bytes(data)
    tmp.replace(p)
    return len(data)


def put_file(key: str, src: Path) -> int:
    p = _path(key)
    p.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, p)
    return p.stat().st_size


def get(key: str) -> bytes:
    return _path(key).read_bytes()


def exists(key: str) -> bool:
    return _path(key).is_file()


def stream(key: str, chunk: int = 1 << 16) -> Iterator[bytes]:
    with _path(key).open("rb") as f:
        while b := f.read(chunk):
            yield b


def delete(key: str) -> None:
    _path(key).unlink(missing_ok=True)


def delete_prefix(prefix: str) -> int:
    """删除 prefix 下的全部对象（prefix 当作目录；返回删除的文件数）。"""
    p = _path(prefix.rstrip("/"))
    if not p.exists():
        return 0
    n = sum(1 for x in p.rglob("*") if x.is_file()) if p.is_dir() else 1
    shutil.rmtree(p) if p.is_dir() else p.unlink()
    return n
