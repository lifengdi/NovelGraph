"""以超级用户（或托管库主账号）执行 3.2 第一步：角色、库级权限、扩展；并给登录角色设置密码。

用法：
  SUPERUSER_DATABASE_URL=postgresql://postgres:xxx@host/novelgraph \
  NG_ROLE_PASSWORDS='novel_app=...,novel_auth=...,novel_migrator=...,novel_cron=...,novel_backup=...' \
  python -m ops.bootstrap_db

只执行一次；角色已存在时跳过建角色，只更新密码。恢复到新库时先 CREATE DATABASE、再连到该库执行本脚本（12 节）。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import psycopg
from psycopg import sql

SQL = Path(__file__).resolve().parent.parent / "sql" / "000_bootstrap_superuser.sql"
LOGIN_ROLES = ["novel_app", "novel_auth", "novel_migrator", "novel_cron", "novel_backup"]


def run_bootstrap(conn: psycopg.Connection) -> bool:
    """在当前库里执行 3.2 第一步（autocommit 连接）。返回角色是否已存在（已存在时只重跑库级权限、schema 权限、扩展）。"""
    exists = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = 'novel_owner'").fetchone()
    text = SQL.read_text(encoding="utf-8")
    if exists:
        # 角色是集群级的，已存在；库级权限、schema 权限、扩展是库级的，在新库里重跑（恢复到新库时同样需要）
        keep = [ln for ln in text.splitlines()
                if not ln.lstrip().upper().startswith(("CREATE ROLE", "ALTER ROLE", "GRANT NOVEL_RO TO"))]
        conn.execute("\n".join(keep))
    else:
        conn.execute(text)
    return bool(exists)


def main() -> int:
    url = os.environ.get("SUPERUSER_DATABASE_URL")
    if not url:
        print("缺少 SUPERUSER_DATABASE_URL", file=sys.stderr)
        return 2
    pw = dict(p.split("=", 1) for p in os.environ.get("NG_ROLE_PASSWORDS", "").split(",") if "=" in p)
    with psycopg.connect(url, autocommit=True) as conn:
        print("角色已存在，已重跑库级与 schema 权限、扩展" if run_bootstrap(conn) else "已创建角色与扩展")
        for role in LOGIN_ROLES:
            if role in pw:
                conn.execute(sql.SQL("ALTER ROLE {} PASSWORD {}").format(sql.Identifier(role), sql.Literal(pw[role])))
        print("已设置密码：", ", ".join(r for r in LOGIN_ROLES if r in pw))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
