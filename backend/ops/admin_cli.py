"""管理命令（16.1）：唯一管理员忘记密码时在服务器上执行。

  python -m ops.admin_cli reset-password <用户名>

生成一次性临时密码并打印，同时注销该用户的全部会话。登录密码与加密口令相互独立，重置不影响正文。
连接用 novel_auth（AUTH_DATABASE_URL）。
"""
from __future__ import annotations

import argparse
import asyncio
import sys

from app import db
from app.security import hash_password, new_token


async def reset_password(username: str) -> str | None:
    pw = new_token(9)
    async with db.tx("auth") as c:
        row = await db.one(c, "UPDATE app_user SET password_hash = :h WHERE username = :u AND NOT username LIKE 'deleted-%' RETURNING id",
                           h=hash_password(pw), u=username)
        if not row:
            return None
        await db.execute(c, "DELETE FROM user_session WHERE user_id = :id", id=row["id"])
        await db.execute(c, "DELETE FROM login_attempt WHERE key = :k", k=f"user:{username}")
    return pw


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m ops.admin_cli")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("reset-password", help="重置某个用户的登录密码").add_argument("username")
    a = ap.parse_args(argv)

    async def go():
        try:
            return await reset_password(a.username)
        finally:
            await db.dispose_all()
    pw = asyncio.run(go())
    if pw is None:
        print(f"用户 {a.username} 不存在", file=sys.stderr)
        return 1
    print(f"临时密码：{pw}\n请立即登录并修改密码；该用户所有会话已注销。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
