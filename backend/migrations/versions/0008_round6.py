"""第 6 轮复审整改（H1–H9）"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from sqlfile import run_sql

revision = "0008"
down_revision = '0007'
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql("008_round6.sql")


def downgrade() -> None:
    raise RuntimeError("一期不支持降级，请用备份恢复")
