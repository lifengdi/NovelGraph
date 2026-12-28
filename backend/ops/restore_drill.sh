#!/usr/bin/env bash
# 恢复演练（12 节 K14）：把最新备份恢复到临时库，跑 CI 守卫（必须 0 行），然后删临时库。每月跑一次。
#
# 必需环境变量：
#   SUPERUSER_DATABASE_URL  超级用户连到 postgres 库，例如 postgresql://postgres:xxx@127.0.0.1:55432/postgres
#   BACKUP_FILE             备份文件（.dump 或 .age）；不给就取 OBJECT_STORE_DIR/backups 下最新的一个
# 可选：
#   AGE_IDENTITY            解密 .age 用的私钥文件
#   NG_ROLE_PASSWORDS       传给 ops.bootstrap_db（角色已存在时只更新密码）
#   KEEP_DB=1               演练后保留临时库
set -euo pipefail
cd "$(dirname "$0")/.."
PY="${PYTHON:-.venv/bin/python}"
: "${SUPERUSER_DATABASE_URL:?need SUPERUSER_DATABASE_URL}"
for t in createdb dropdb pg_restore psql; do command -v "$t" >/dev/null || { echo "缺少 $t（安装 PostgreSQL 客户端）" >&2; exit 2; }; done

BACKUP_FILE="${BACKUP_FILE:-$(ls -t "${OBJECT_STORE_DIR:-./data/objects}"/backups/*.dump* 2>/dev/null | head -1 || true)}"
[ -n "$BACKUP_FILE" ] && [ -f "$BACKUP_FILE" ] || { echo "找不到备份文件" >&2; exit 2; }

DB="ng_drill_$(date +%Y%m%d%H%M%S)"
BASE="${SUPERUSER_DATABASE_URL%/*}"            # 去掉库名
SU_DB="$BASE/$DB"
WORK="$(mktemp -d)"; trap 'rm -rf "$WORK"; [ "${KEEP_DB:-}" = 1 ] || dropdb --maintenance-db="$SUPERUSER_DATABASE_URL" --if-exists "$DB" >/dev/null 2>&1 || true' EXIT

DUMP="$BACKUP_FILE"
if [[ "$BACKUP_FILE" == *.age ]]; then
  : "${AGE_IDENTITY:?备份是 age 加密的，需要 AGE_IDENTITY}"
  command -v age >/dev/null || { echo "缺少 age" >&2; exit 2; }
  DUMP="$WORK/restore.dump"; age -d -i "$AGE_IDENTITY" -o "$DUMP" "$BACKUP_FILE"
fi

echo "1) createdb $DB"
createdb --maintenance-db="$SUPERUSER_DATABASE_URL" "$DB"
echo "2) 超级用户执行 bootstrap（角色、库级权限、扩展）"
SUPERUSER_DATABASE_URL="$SU_DB" "$PY" -m ops.bootstrap_db
echo "3) pg_restore"
pg_restore --no-owner --no-comments --role=novel_owner -d "$SU_DB" "$DUMP"
echo "4) CI 守卫（必须 0 行）"
OUT="$(psql "$SU_DB" -At -f sql/ci_guard.sql)"
if [ -n "$OUT" ]; then echo "CI 守卫有输出，恢复不合格：" >&2; echo "$OUT" >&2; exit 1; fi
echo "5) 校验查询"
psql "$SU_DB" -At -c "select 'app_user', count(*) from app_user union all select 'world', count(*) from world union all select 'entity', count(*) from entity"
echo "恢复演练通过：$BACKUP_FILE -> $DB"
