"""收尾迁移与完整性约束（17）"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from sqlfile import run_sql

revision = "0007"
down_revision = '0006'
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql("007_integrity.sql")


def downgrade() -> None:
    raise RuntimeError("一期不支持降级，请用备份恢复")
