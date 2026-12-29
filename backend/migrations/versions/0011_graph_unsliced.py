"""关系图不切片时包含书内关系"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from sqlfile import run_sql

revision = "0011"
down_revision = '0010'
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql("011_graph_unsliced.sql")


def downgrade() -> None:
    raise RuntimeError("一期不支持降级，请用备份恢复")
