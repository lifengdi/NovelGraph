from pathlib import Path

from alembic import op

SQL_DIR = Path(__file__).resolve().parent.parent / "sql"


def run_sql(name: str) -> None:
    sql = (SQL_DIR / name).read_text(encoding="utf-8")
    # 走 psycopg 原生连接、不带参数：不做 % 占位符处理，可以一次执行多条语句
    raw = op.get_bind().connection.driver_connection
    raw.execute(sql)
