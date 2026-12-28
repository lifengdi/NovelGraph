"""第 7 轮复审整改（G1–G10）"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from sqlfile import run_sql

revision = "0010"
down_revision = '0009'
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql("010_round7.sql")


def downgrade() -> None:
    raise RuntimeError("一期不支持降级，请用备份恢复")
