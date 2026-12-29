"""关闭正文加密（解除加密）"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from sqlfile import run_sql

revision = "0012"
down_revision = '0011'
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql("012_decrypt_world.sql")


def downgrade() -> None:
    raise RuntimeError("一期不支持降级，请用备份恢复")
