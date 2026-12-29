#!/usr/bin/env bash
# 升级：构建（或拉取）镜像 -> 迁移 -> 滚动重启。迁移必须向后兼容一个版本（12 节），所以先迁移再换 App。
# 用法：NG_VERSION=1.1 scripts/upgrade.sh [--pull]    --pull：从镜像仓库拉取而不是本地构建
set -euo pipefail
source "$(dirname "$0")/_common.sh"; need_env
if [ "${1:-}" = "--pull" ]; then "${DC[@]}" pull --ignore-buildable 2>/dev/null || "${DC[@]}" pull; else "${DC[@]}" build; fi
if grep -q '@db:5432/' .env; then "${DC[@]}" up -d --wait db; fi
"${DC[@]}" --profile ops run --rm -T migrate </dev/null
# app：先起新容器再换，gunicorn 多 worker；网关与 cron 单实例，直接重建
"${DC[@]}" up -d --no-deps --wait app
"${DC[@]}" up -d --no-deps ws-gateway cron
"${DC[@]}" up -d --no-deps caddy
"${DC[@]}" ps
SITE=$(grep -E '^SITE_ADDRESS=' .env | cut -d= -f2-); PORT=$(grep -E '^HTTPS_BIND=' .env | sed -E 's/.*:([0-9]+)$/\1/')
URL="https://$SITE$([ "${PORT:-443}" = 443 ] || echo ":$PORT")"
[ "$SITE" = ":80" ] && URL="http://127.0.0.1:$(grep -E '^HTTP_BIND=' .env | sed -E 's/.*:([0-9]+)$/\1/')"
for i in 1 2 3 4 5; do curl -fsS -k --max-time 5 "$URL/api/health" 2>/dev/null && echo && exit 0; sleep 2; done
echo "（$URL/api/health 没有响应：域名未解析到本机，或服务还在启动，请稍后自行核对）"
