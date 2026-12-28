"""命令行：novelgraph-worker login|logout|status|refresh-keys|run|install-service|uninstall-service"""
from __future__ import annotations

import argparse
import asyncio
import getpass
import logging
import sys

from . import crypto, service
from .client import ApiClient, ApiError
from .config import config_path, load_config
from .keystore import Keystore
from .login import LoginError, do_login, refresh_all


def _status(ks: Keystore, cfg) -> int:
    tok, pk = ks.device_token(), ks.private_keys()
    print(f"config:   {config_path()}\nserver:   {cfg.server or '-'}\nmodel:    {cfg.model} / {cfg.embed_model}")
    print(f"keychain: device token {'yes' if tok else 'NO'}, private key {'yes (key_no=%s)' % pk['key_no'] if pk else 'NO'}")
    for w, vs in ks.deks().items():
        print(f"  world {w}: DEK versions {sorted(int(v) for v in vs)}")
    if tok and cfg.server:
        async def probe():
            api = ApiClient(cfg.server, tok, timeout=10)
            try:
                me = await api.me()
                print(f"server:   OK, user {me.get('username')}, device {me.get('device_id')}, {len(me.get('worlds', []))} worlds")
            except Exception as e:
                print(f"server:   unreachable or rejected: {e}")
            finally:
                await api.aclose()
        asyncio.run(probe())
    return 0 if tok and pk else 1


async def _run(cfg, ks: Keystore) -> int:
    from .localdb import VectorDB
    from .ollama import Ollama
    from .runner import Runner
    from .ws import WorkerWS

    tok = ks.device_token()
    if not tok or not cfg.server:
        print("not logged in: run `novelgraph-worker login <url>`", file=sys.stderr)
        return 1
    api = ApiClient(cfg.server, tok)
    me = await api.me()
    cfg.apply_device_config(me.get("config"))
    vdb = VectorDB(cfg.vector_db())
    logging.getLogger("novelgraph").info("vector backend: %s", vdb.backend)
    ollama = Ollama(cfg.ollama_url, cfg.model, cfg.embed_model, cfg.keep_alive)

    async def refresh_world(w: str) -> None:
        await refresh_all(api, ks, only_world=w)

    runner = Runner(cfg, api, ollama, ks, vdb, worlds={crypto.norm_uuid(w["id"]): w for w in me.get("worlds", [])},
                    refresh_world=refresh_world)
    ws = WorkerWS(cfg.server, tok, runner.on_ws, is_busy=lambda: runner.busy)
    runner.ws = ws
    wst = asyncio.create_task(ws.run())
    rt = asyncio.create_task(runner.run())
    done, pending = await asyncio.wait({wst, rt}, return_when=asyncio.FIRST_COMPLETED)
    runner.stop()
    ws.stop()
    for t in pending:
        t.cancel()
    await api.aclose()
    await ollama.aclose()
    if ws.revoked:
        print("device token revoked; run `novelgraph-worker logout` and log in again", file=sys.stderr)
        return 2
    return 0


def main(argv: list[str] | None = None, ks: Keystore | None = None) -> int:
    ap = argparse.ArgumentParser(prog="novelgraph-worker")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("login", help="登录：输入设备令牌与加密口令")
    s.add_argument("url")
    s.add_argument("--accept-new-owner", action="store_true", help="所有者安全码变化后，核对无误再使用")
    sub.add_parser("logout", help="清除钥匙串里的令牌、私钥、DEK")
    sub.add_parser("status", help="显示配置与钥匙串状态")
    s = sub.add_parser("refresh-keys", help="重新取各世界的 DEK（key_rotated 时自动执行）")
    s.add_argument("--world")
    s.add_argument("--accept-new-owner", action="store_true")
    sub.add_parser("run", help="前台运行 Worker")
    s = sub.add_parser("install-service", help="生成 launchd plist 并打印 launchctl 命令（不自动加载）")
    s.add_argument("--dir", help="plist 目录（默认 ~/Library/LaunchAgents）")
    s = sub.add_parser("uninstall-service")
    s.add_argument("--dir")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    ks = ks or Keystore()
    cfg = load_config()
    try:
        if a.cmd == "login":
            token = getpass.getpass("设备令牌（网页 个人设置→设备 生成）: ").strip()
            pw = getpass.getpass("加密口令（不会保存）: ")
            r = asyncio.run(do_login(a.url, token, pw, ks, cfg, accept_new_owner=a.accept_new_owner))
            print(f"登录成功：{r['user']}，设备 {r['device_id']}；本人安全码 {r['fingerprint']}")
            for w, v in r["worlds"].items():
                print(f"  世界 {w}: DEK 版本 {v}")
            for w in r["warnings"]:
                print("  警告:", w)
            return 0
        if a.cmd == "logout":
            ks.clear()
            print("已清除钥匙串中的设备令牌、私钥与 DEK")
            return 0
        if a.cmd == "status":
            return _status(ks, cfg)
        if a.cmd == "refresh-keys":
            tok = ks.device_token()
            if not tok:
                print("not logged in", file=sys.stderr)
                return 1

            async def go():
                api = ApiClient(cfg.server, tok)
                try:
                    return await refresh_all(api, ks, a.world, a.accept_new_owner)
                finally:
                    await api.aclose()
            res, warns = asyncio.run(go())
            for w, v in res.items():
                print(f"世界 {w}: DEK 版本 {v}")
            for w in warns:
                print("警告:", w)
            return 0
        if a.cmd == "run":
            return asyncio.run(_run(cfg, ks))
        if a.cmd == "install-service":
            p, cmds = service.install(directory=__import__("pathlib").Path(a.dir) if a.dir else None)
            print(f"已写入 {p}\n请手动执行：")
            print("\n".join("  " + c for c in cmds))
            print("注意：Ollama 服务本身也需要 OLLAMA_KEEP_ALIVE=30m、OLLAMA_MAX_LOADED_MODELS=2（launchctl setenv 或 Ollama 的 plist）。")
            return 0
        if a.cmd == "uninstall-service":
            p, cmds = service.uninstall(directory=__import__("pathlib").Path(a.dir) if a.dir else None)
            print(f"已删除 {p}（如存在）。如已加载，请先执行：\n  " + "\n  ".join(cmds))
            return 0
    except (LoginError, crypto.CryptoError, ApiError) as e:
        print(f"错误：{e}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
