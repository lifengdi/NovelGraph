#!/usr/bin/env bash
# 恢复演练：最新备份 -> 临时库 -> bootstrap -> pg_restore -> CI 守卫（0 行）-> 校验查询 -> 删临时库。
# 用法：[BACKUP_FILE=/data/objects/backups/xxx.dump.age] [AGE_IDENTITY_FILE=/path/to/age.key] scripts/restore-drill.sh
# 实际执行 backend/ops/restore_drill.sh（已在镜像的 /app/ops 里），在 compose 内网里连库。
set -euo pipefail
source "$(dirname "$0")/_common.sh"; need_env
SU=$(grep -E '^SUPERUSER_DATABASE_URL=' .env.ops | cut -d= -f2-)
export AGE_IDENTITY_FILE="${AGE_IDENTITY_FILE:-}"
ARGS=(-e "SUPERUSER_DATABASE_URL=${SU%/*}/postgres")
[ -n "${BACKUP_FILE:-}" ] && ARGS+=(-e "BACKUP_FILE=$BACKUP_FILE")
"${DC[@]}" --profile ops run --rm -T --no-deps "${ARGS[@]}" restore-drill </dev/null
