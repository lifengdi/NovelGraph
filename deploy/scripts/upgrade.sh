#!/usr/bin/env bash
# 升级：拉取（或构建）镜像 -> 迁移 -> 滚动重启。迁移必须向后兼容一个版本（12 节），所以先迁移再换 App。
# 用法：NG_VERSION=v1.1.0 scripts/upgrade.sh [--pull|--build] [--only app|web] [--force]
#   拉取还是构建，默认看 .env 的 NG_INSTALL_MODE（image / build，没写算 build）；一般用 install.sh 切换，它会一起改镜像名和版本
#   默认只重打有改动的镜像：backend/ 变了才打 app 镜像，frontend/（或 Caddyfile 构建文件）变了才打 web（caddy）镜像
#   --only app|web  只打这一个镜像（不看有没有改动）    --force  两个都打
#   --pull          这次从镜像仓库拉取（NG_APP_IMAGE / NG_WEB_IMAGE 要指向镜像仓库）
#   --build         这次本地构建
set -euo pipefail
source "$(dirname "$0")/_common.sh"; need_env
PULL=""; ONLY=""; FORCE=0
while [ $# -gt 0 ]; do case "$1" in
  --pull) PULL=1; shift;; --build) PULL=0; shift;; --force) FORCE=1; shift;;
  --only) ONLY=$2; shift 2;; --only=*) ONLY=${1#*=}; shift;;
  *) echo "未知参数 $1" >&2; exit 2;; esac; done
case "$ONLY" in ""|app|web) ;; caddy) ONLY=web;; *) echo "--only 只能是 app 或 web" >&2; exit 2;; esac

envv() { grep -E "^$1=" .env | tail -1 | cut -d= -f2- || true; }
VER=${NG_VERSION:-$(envv NG_VERSION)}; VER=${VER:-1.0}
APP_IMAGE=${NG_APP_IMAGE:-$(envv NG_APP_IMAGE)}; APP_IMAGE=${APP_IMAGE:-novelgraph/app}
WEB_IMAGE=${NG_WEB_IMAGE:-$(envv NG_WEB_IMAGE)}; WEB_IMAGE=${WEB_IMAGE:-novelgraph/caddy}
if [ -z "$PULL" ]; then [ "$(envv NG_INSTALL_MODE)" = image ] && PULL=1 || PULL=0; fi
PIP=$(envv PIP_INDEX_URL); APK=$(envv APK_MIRROR); NPM=$(envv NPM_REGISTRY)
# 版本信息：镜像里没有 .git，所以在宿主机读出来，用 --build-arg 传进去
GIT_VER=$(git -C .. describe --tags --always --dirty 2>/dev/null || echo dev)
GIT_SHA=$(git -C .. rev-parse --short HEAD 2>/dev/null || true)
BUILD_AT=$(date -u +%Y-%m-%dT%H:%M:%SZ)
export GIT_VER GIT_SHA BUILD_AT

# 新版 compose 构建要求 buildx >= 0.17；没有或太旧时改用 docker build 逐个构建（效果相同，只是缓存差一些）
buildx_ok() { local v; v=$(docker buildx version 2>/dev/null | grep -oE 'v?[0-9]+\.[0-9]+' | head -1 | tr -d v) || return 1
  [ -n "$v" ] && [ "${v%%.*}" -gt 0 -o "${v#*.}" -ge 17 ]; }

# 改动指纹：源码目录的 git 树哈希 + 构建参数。工作区有未提交改动、或不是 git 安装时，返回空（= 一定重打）
STAMP=.build-stamp
fingerprint() { # fingerprint app|web
  local dirs args
  if [ "$1" = app ]; then dirs="../backend"; args="$VER|$PIP|$APK"; else dirs="../frontend Dockerfile.caddy"; args="$VER|$NPM"; fi
  git -C .. rev-parse --git-dir >/dev/null 2>&1 || return 0
  [ -z "$(git -C . status --porcelain -- $dirs 2>/dev/null)" ] || return 0
  local t=""; for d in $dirs; do t="$t$(git -C . rev-parse "HEAD:./$d" 2>/dev/null)"; done
  printf '%s|%s' "$t" "$args" | { shasum 2>/dev/null || sha1sum; } | cut -c1-16
}
stamp_get() { grep -E "^$1=" "$STAMP" 2>/dev/null | cut -d= -f2- || true; }
stamp_set() { { grep -vE "^$1=" "$STAMP" 2>/dev/null || true; echo "$1=$2"; } > "$STAMP.tmp" && mv "$STAMP.tmp" "$STAMP"; }
image_of() { [ "$1" = app ] && echo "$APP_IMAGE:$VER" || echo "$WEB_IMAGE:$VER"; }
need_build() { # need_build app|web -> 0 要打
  [ "$FORCE" = 1 ] && return 0
  [ -n "$ONLY" ] && { [ "$ONLY" = "$1" ]; return; }
  docker image inspect "$(image_of "$1")" >/dev/null 2>&1 || return 0
  local f; f=$(fingerprint "$1"); [ -z "$f" ] || [ "$f" != "$(stamp_get "$1")" ]
}
build_one() { # build_one app|web
  local svc; [ "$1" = app ] && svc=app || svc=caddy
  echo "==> 构建 $(image_of "$1")（版本 ${GIT_VER}）"
  if buildx_ok; then "${DC[@]}" build "$svc"
  else
    local b=(docker build); docker buildx version >/dev/null 2>&1 || b=(env DOCKER_BUILDKIT=0 docker build)
    if [ "$1" = app ]; then "${b[@]}" -t "$(image_of app)" --build-arg "PIP_INDEX_URL=${PIP:-https://pypi.org/simple}" --build-arg "APK_MIRROR=$APK" --build-arg "GIT_VER=$GIT_VER" --build-arg "GIT_SHA=$GIT_SHA" --build-arg "BUILD_AT=$BUILD_AT" ../backend
    else "${b[@]}" -t "$(image_of web)" -f Dockerfile.caddy --build-arg "RELEASE_VERSION=$GIT_VER" --build-arg "NPM_REGISTRY=${NPM:-https://registry.npmjs.org}" ../frontend; fi
  fi
  local f; f=$(fingerprint "$1"); [ -n "$f" ] && stamp_set "$1" "$f" || true
}

BUILT_APP=0; BUILT_WEB=0
if [ "$PULL" = 1 ]; then
  # 不用 compose pull：带 build 段的服务拉取失败时它只警告，随后 up 会悄悄改成本地构建
  for s in app web; do
    [ -z "$ONLY" ] || [ "$ONLY" = "$s" ] || continue
    echo "==> 拉取 $(image_of "$s")"
    if [ "$FORCE" = 0 ] && docker image inspect "$(image_of "$s")" >/dev/null 2>&1; then echo "本机已有，不再拉取（--force 重新拉）"
    else docker pull "$(image_of "$s")" || { echo "拉取失败，没有改动正在运行的服务" >&2; exit 1; }; fi
    [ "$s" = app ] && BUILT_APP=1 || BUILT_WEB=1
  done
else
  buildx_ok || echo "（docker buildx 没有或低于 0.17，改用 docker build 构建）"
  if need_build app; then build_one app; BUILT_APP=1; else echo "==> 后端没有改动，跳过 app 镜像"; fi
  if need_build web; then build_one web; BUILT_WEB=1; else echo "==> 前端没有改动，跳过 web 镜像"; fi
fi
if grep -q '@db:5432/' .env; then "${DC[@]}" up -d --wait db; fi
# 迁移脚本在 app 镜像里：app 镜像没变就不用再跑（--force 时照跑）
if [ "$BUILT_APP" = 1 ] || [ "$FORCE" = 1 ]; then "${DC[@]}" --profile ops run --rm -T migrate </dev/null; fi
# app：先起新容器再换，gunicorn 多 worker；网关与 cron 单实例，直接重建。镜像没变的容器 compose 不会重建
"${DC[@]}" up -d --no-deps --wait app
"${DC[@]}" up -d --no-deps ws-gateway cron
"${DC[@]}" up -d --no-deps caddy
"${DC[@]}" ps
SITE=$(grep -E '^SITE_ADDRESS=' .env | cut -d= -f2-); PORT=$(grep -E '^HTTPS_BIND=' .env | sed -E 's/.*:([0-9]+)$/\1/')
URL="https://$SITE$([ "${PORT:-443}" = 443 ] || echo ":$PORT")"
[ "$SITE" = ":80" ] && URL="http://127.0.0.1:$(grep -E '^HTTP_BIND=' .env | sed -E 's/.*:([0-9]+)$/\1/')"
for i in 1 2 3 4 5; do curl -fsS -k --max-time 5 "$URL/api/health" 2>/dev/null && echo && exit 0; sleep 2; done
echo "（$URL/api/health 没有响应：域名未解析到本机，或服务还在启动，请稍后自行核对）"
