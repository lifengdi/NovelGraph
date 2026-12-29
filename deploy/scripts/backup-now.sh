#!/usr/bin/env bash
# 立即做一次备份：novel_backup 身份 pg_dump，配了 BACKUP_AGE_RECIPIENT 则 age 加密，写到 objects 卷的 backups/ 下。
set -euo pipefail
source "$(dirname "$0")/_common.sh"; need_env
"${DC[@]}" run --rm -T --no-deps cron python -m ops.backup </dev/null
"${DC[@]}" run --rm -T --no-deps cron ls -l /data/objects/backups </dev/null
