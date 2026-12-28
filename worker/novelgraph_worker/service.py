"""launchd 服务：只生成/删除 plist 并打印 launchctl 命令，不真的 load。"""
from __future__ import annotations

import os
import plistlib
import shutil
import sys
from pathlib import Path

LABEL = "com.novelgraph.worker"


def agents_dir() -> Path:
    return Path.home() / "Library" / "LaunchAgents"


def plist_path(directory: Path | None = None) -> Path:
    return (directory or agents_dir()) / f"{LABEL}.plist"


def build_plist(log_dir: Path | None = None, program: list[str] | None = None) -> dict:
    logs = log_dir or Path.home() / "Library" / "Logs"
    exe = shutil.which("novelgraph-worker")
    args = program or ([exe, "run"] if exe else [sys.executable, "-m", "novelgraph_worker", "run"])
    return {
        "Label": LABEL,
        "ProgramArguments": args,
        "RunAtLoad": True,
        "KeepAlive": True,
        "ProcessType": "Background",
        "StandardOutPath": str(logs / "novelgraph-worker.log"),
        "StandardErrorPath": str(logs / "novelgraph-worker.log"),
        "EnvironmentVariables": {"OLLAMA_KEEP_ALIVE": "30m", "OLLAMA_MAX_LOADED_MODELS": "2",
                                 "PATH": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"},
    }


def install(directory: Path | None = None, log_dir: Path | None = None, program: list[str] | None = None) -> tuple[Path, list[str]]:
    p = plist_path(directory)
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "wb") as f:
        plistlib.dump(build_plist(log_dir, program), f)
    uid = os.getuid()
    return p, [f"launchctl bootstrap gui/{uid} {p}", f"launchctl kickstart -k gui/{uid}/{LABEL}"]


def uninstall(directory: Path | None = None) -> tuple[Path, list[str]]:
    p = plist_path(directory)
    cmds = [f"launchctl bootout gui/{os.getuid()}/{LABEL}"]
    if p.exists():
        p.unlink()
    return p, cmds
