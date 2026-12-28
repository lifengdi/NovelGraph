"""Alembic 环境：以 novel_migrator 连接执行 sql/ 目录下的原始 SQL。"""
import os

from alembic import context
from sqlalchemy import create_engine

url = os.environ.get("MIGRATOR_DATABASE_URL", "postgresql+psycopg://novel_migrator:dev_migrator@127.0.0.1:55432/novelgraph")


def run() -> None:
    engine = create_engine(url)
    with engine.connect() as conn:
        # 【M6】属主统一为 novel_owner（ALTER ROLE ... SET role 已设置；这里再显式设一次，兼容托管库）
        conn.exec_driver_sql("SET ROLE novel_owner")
        context.configure(connection=conn, target_metadata=None, transaction_per_migration=True)
        with context.begin_transaction():
            context.run_migrations()
        conn.commit()


run()
