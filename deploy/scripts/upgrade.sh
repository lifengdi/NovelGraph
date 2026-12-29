#!/usr/bin/env bash
# 升级：构建（或拉取）镜像 -> 迁移 -> 滚动重启。迁移必须向后兼容一个版本（12 节），所以先迁移再换 App。
# 用法：NG_VERSION=1.1 scripts/upgrade.sh [--pull]    --pull：从镜像仓库拉取而不是本地构建
set -euo pipefail
source "$(dirname "$0")/_common.sh"; need_env
# 新版 compose 构建要求 buildx >= 0.17；没有或太旧时改用 docker build 逐个构建（效果相同）
buildx_ok() { local v; v=$(docker buildx version 2>/dev/null | grep -oE 'v?[0-9]+\.[0-9]+' | head -1 | tr -d v) || return 1
  [ -n "$v" ] && [ "${v%%.*}" -gt 0 -o "${v#*.}" -ge 17 ]; }
build_images() {
  if buildx_ok; then "${DC[@]}" build && return; fi
  echo "（docker buildx 没有或低于 0.17，改用 docker build 构建）"
  envv() { grep -E "^$1=" .env | tail -1 | cut -d= -f2- || true; }
  local ver pip apt npm; ver=${NG_VERSION:-$(envv NG_VERSION)}; ver=${ver:-1.0}
  pip=$(envv PIP_INDEX_URL); apt=$(envv APT_MIRROR); npm=$(envv NPM_REGISTRY)
  local b=(docker build); docker buildx version >/dev/null 2>&1 || b=(env DOCKER_BUILDKIT=0 docker build)
  "${b[@]}" -t "novelgraph/app:$ver" --build-arg "PIP_INDEX_URL=${pip:-https://pypi.org/simple}" --build-arg "APT_MIRROR=$apt" ../backend
  "${b[@]}" -t "novelgraph/caddy:$ver" -f Dockerfile.caddy --build-arg "RELEASE_VERSION=$ver" --build-arg "NPM_REGISTRY=${npm:-https://registry.npmjs.org}" ../frontend
}
if [ "${1:-}" = "--pull" ]; then "${DC[@]}" pull --ignore-buildable 2>/dev/null || "${DC[@]}" pull; else build_images; fi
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
