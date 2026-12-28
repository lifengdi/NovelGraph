"""身份函数、RLS、触发器（3.4）"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from sqlfile import run_sql

revision = "0003"
down_revision = '0002'
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql("003_roles_rls.sql")


def downgrade() -> None:
    raise RuntimeError("一期不支持降级，请用备份恢复")
