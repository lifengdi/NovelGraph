#!/usr/bin/env bash
# 升级：构建（或拉取）镜像 -> 迁移 -> 滚动重启。迁移必须向后兼容一个版本（12 节），所以先迁移再换 App。
# 用法：NG_VERSION=1.1 scripts/upgrade.sh [--pull]    --pull：从镜像仓库拉取而不是本地构建
set -euo pipefail
source "$(dirname "$0")/_common.sh"; need_env
if [ "${1:-}" = "--pull" ]; then "${DC[@]}" pull --ignore-buildable 2>/dev/null || "${DC[@]}" pull; else "${DC[@]}" build; fi
if grep -q '@db:5432/' .env; then "${DC[@]}" up -d --wait db; fi
"${DC[@]}" --profile ops run --rm migrate
# app：先起新容器再换，gunicorn 多 worker；网关与 cron 单实例，直接重建
"${DC[@]}" up -d --no-deps --wait app
"${DC[@]}" up -d --no-deps ws-gateway cron
"${DC[@]}" up -d --no-deps caddy
"${DC[@]}" ps
curl -fsS -k --max-time 5 "https://$(grep -E '^SITE_ADDRESS=' .env | cut -d= -f2-)/api/health" 2>/dev/null && echo || echo "（外部健康检查未通过或域名未解析，请自行核对）"
