"""演示页对齐（16.13）"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from sqlfile import run_sql

revision = "0006"
down_revision = '0005'
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql("006_demo_alignment.sql")


def downgrade() -> None:
    raise RuntimeError("一期不支持降级，请用备份恢复")
