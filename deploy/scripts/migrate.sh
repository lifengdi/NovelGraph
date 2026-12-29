#!/usr/bin/env bash
# 先 ops.bootstrap_db（角色、权限、扩展；幂等），再 alembic upgrade head。
set -euo pipefail
source "$(dirname "$0")/_common.sh"; need_env
if grep -q '@db:5432/' .env; then "${DC[@]}" up -d --wait db; fi
"${DC[@]}" --profile ops run --rm -T migrate </dev/null
