"""配置文件 ~/Library/Application Support/novelgraph-worker/config.toml。"""
from __future__ import annotations

import os
import tomllib
from dataclasses import asdict, dataclass, fields
from pathlib import Path


def home_dir() -> Path:
    env = os.environ.get("NOVELGRAPH_WORKER_HOME")
    return Path(env) if env else Path.home() / "Library" / "Application Support" / "novelgraph-worker"


def config_path() -> Path:
    return home_dir() / "config.toml"


@dataclass
class Config:
    server: str = ""
    model: str = "qwen3:8b"
    embed_model: str = "bge-m3"
    num_ctx_extract: int = 8192
    num_ctx_ask: int = 12288
    keep_alive: str = "30m"
    night_window: str = ""          # "00:00-07:00"；空 = 不限制
    export_dir: str = str(Path.home() / "Documents" / "NovelGraph Exports")
    ollama_url: str = "http://127.0.0.1:11434"
    db_path: str = ""               # 空 = <home>/vectors.sqlite3

    def vector_db(self) -> Path:
        return Path(self.db_path) if self.db_path else home_dir() / "vectors.sqlite3"

    def apply_device_config(self, dc: dict | None) -> None:
        """服务端 device_token.config 里的同名字段覆盖本地（模型、num_ctx、keep_alive、night_window）。"""
        for k in ("model", "embed_model", "num_ctx_extract", "num_ctx_ask", "keep_alive", "night_window"):
            if dc and dc.get(k) not in (None, ""):
                setattr(self, k, dc[k])
        if dc and dc.get("num_ctx") and "num_ctx_extract" not in dc:
            self.num_ctx_extract = int(dc["num_ctx"])


def load_config(path: Path | None = None) -> Config:
    p = path or config_path()
    cfg = Config()
    if p.exists():
        data = tomllib.loads(p.read_text("utf-8"))
        names = {f.name for f in fields(Config)}
        for k, v in data.items():
            if k in names:
                setattr(cfg, k, v)
    return cfg


def _toml_val(v) -> str:
    if isinstance(v, int):
        return str(v)
    return '"' + str(v).replace("\\", "\\\\").replace('"', '\\"') + '"'


def save_config(cfg: Config, path: Path | None = None) -> Path:
    p = path or config_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("".join(f"{k} = {_toml_val(v)}\n" for k, v in asdict(cfg).items()), "utf-8")
    return p
