"""补充表（16.9）"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from sqlfile import run_sql

revision = "0005"
down_revision = '0003'
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql("005_more_tables.sql")


def downgrade() -> None:
    raise RuntimeError("一期不支持降级，请用备份恢复")
