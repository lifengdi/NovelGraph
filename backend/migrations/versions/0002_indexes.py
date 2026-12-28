"""索引（3.3）"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from sqlfile import run_sql

revision = "0002"
down_revision = '0001'
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql("002_indexes.sql")


def downgrade() -> None:
    raise RuntimeError("一期不支持降级，请用备份恢复")
