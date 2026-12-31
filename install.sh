#!/usr/bin/env bash
# NovelGraph 一键安装 / 升级脚本（Docker 部署）
#
# 安装（会询问域名和数据库）。默认拉取发布好的镜像，不在本机构建：
#   curl -fsSL https://raw.githubusercontent.com/lifengdi/NovelGraph/master/install.sh | bash
# raw.githubusercontent.com 连不上时用 CDN（可能比仓库晚几小时更新）：
#   curl -fsSL https://cdn.jsdelivr.net/gh/lifengdi/NovelGraph@master/install.sh | bash
# 装好后会生成管理命令 novelgraph（配置与数据都保留）：
#   novelgraph upgrade | status | logs [app] | backup | restart | token | uninstall [--purge]
#
# 参数：
#   --dir DIR        安装目录（默认 root 为 /opt/novelgraph，普通用户为 ~/novelgraph）
#   --domain HOST    站点域名（首次安装必填，交互终端下会询问）；本机试用用 --local
#   --selfhost       使用自带 PostgreSQL 容器（默认）
#   --db-host HOST   使用已有的 PostgreSQL（私网地址）；需先建好空库 novelgraph
#   --behind-nginx   前面已有 Nginx：Caddy 只走 HTTP 并绑 127.0.0.1:18680（可用 --http-port 改），证书由 Nginx 管
#   --local          本机试用：域名 localhost，端口 127.0.0.1:18680 / 18643
#   --image          拉取发布好的镜像（默认）
#   --version VER    安装指定的发布版本，例如 v1.1.0（默认最新正式版）
#   --registry HOST  镜像仓库地址，ghcr.io 慢或不通时换成加速地址（默认 ghcr.io，连不上自动改用 ghcr.nju.edu.cn）
#   --build          不拉镜像，下载代码在本机构建。选过的方式会记住，以后升级沿用；用 --image / --build 切换
#   --ref REF        本机构建用的分支、标签或提交（默认 master；给了它就等于 --build）
#   --repo URL       代码仓库（默认 https://github.com/lifengdi/NovelGraph.git；私有仓库可用 SSH 地址）
#   --http-port N    HTTP 端口（默认 80；--local 为 18680）
#   --https-port N   HTTPS 端口（默认 443；--local 为 18643）
#   --cn             国内网络：本机构建时用阿里云 / npmmirror 的源（pip、npm、apk），首次安装会写进 .env
#   --no-backup      升级前不做备份
#   --uninstall      停止并删除容器（保留数据卷和配置；要连数据一起删用 --purge）
#   --purge          与 --uninstall 一起用：同时删除数据卷（数据库、备份、证书），不可恢复
#   -y, --yes        不询问，全部用默认值
set -euo pipefail

GITHUB=https://github.com/lifengdi/NovelGraph.git
MIRROR=ghcr.nju.edu.cn      # ghcr.io 连不上时的备用镜像站
REPO=${NG_REPO:-}; REF=${NG_REF:-}; VERSION=${NG_VERSION:-}; REGISTRY=${NG_REGISTRY:-}; MODE=""
if [ "$(id -u)" = 0 ]; then DIR=${NG_DIR:-/opt/novelgraph}; else DIR=${NG_DIR:-$HOME/novelgraph}; fi
PROJECT=${NG_PROJECT:-novelgraph}; HTTP_PORT=""; HTTPS_PORT=""
export COMPOSE_PROJECT_NAME=$PROJECT
DOMAIN=""; DBHOST=""; SELF=1; LOCAL=0; PROXY=0; CN=0; BACKUP=1; UNINSTALL=0; PURGE=0; YES=0

say()  { printf '\033[1;32m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m[注意]\033[0m %s\n' "$*" >&2; }
die()  { printf '\033[1;31m[错误]\033[0m %s\n' "$*" >&2; exit 1; }
ask()  { # ask 变量名 提示 默认值：从 /dev/tty 读（管道执行时 stdin 不是终端）
  local __v=$1 __p=$2 __d=${3:-} __a=""
  if [ "$YES" = 1 ] || [ ! -r /dev/tty ]; then printf -v "$__v" '%s' "$__d"; return; fi
  read -r -p "$__p${__d:+ [$__d]}: " __a </dev/tty || true
  printf -v "$__v" '%s' "${__a:-$__d}"
}

retry() { # retry 命令…：网络操作最多试 3 次
  local n
  for n in 1 2 3; do "$@" && return 0; [ "$n" = 3 ] || { warn "没有成功，重试（$((n + 1))/3）"; sleep 3; }; done
  return 1
}

CMD=install
case "${1:-}" in install|upgrade|uninstall|status|logs|backup|restart|token) CMD=$1; shift;; esac
[ "$CMD" = uninstall ] && UNINSTALL=1
LOGSVC=""
while [ $# -gt 0 ]; do case "$1" in
  --dir) DIR=$2; shift 2;; --domain) DOMAIN=$2; shift 2;; --db-host) DBHOST=$2; SELF=0; shift 2;;
  --selfhost) SELF=1; shift;; --behind-nginx) PROXY=1; shift;; --cn) CN=1; shift;; --local) LOCAL=1; shift;; --ref) REF=$2; shift 2;;
  --image) MODE=image; shift;; --build) MODE=build; shift;; --version) VERSION=$2; shift 2;; --registry) REGISTRY=${2%/}; shift 2;; --repo) REPO=$2; shift 2;;
  --http-port) HTTP_PORT=$2; shift 2;; --https-port) HTTPS_PORT=$2; shift 2;;
  --no-backup) BACKUP=0; shift;; --uninstall) UNINSTALL=1; shift;; --purge) PURGE=1; shift;;
  -y|--yes) YES=1; shift;; -h|--help) sed -n '2,33p' "$0" 2>/dev/null || true; exit 0;;
  *) if [ "$CMD" = logs ] && [ -z "$LOGSVC" ]; then LOGSVC=$1; shift; else die "未知参数 $1（--help 查看用法）"; fi;; esac; done

# 已安装时沿用当时的 compose 项目名
if [ -z "${NG_PROJECT:-}" ] && [ -f "$DIR/deploy/.env" ]; then
  p=$(grep -E '^COMPOSE_PROJECT_NAME=' "$DIR/deploy/.env" | cut -d= -f2-); [ -n "$p" ] && PROJECT=$p
fi
export COMPOSE_PROJECT_NAME=$PROJECT

# ---------- 环境检查 ----------
command -v docker >/dev/null || die "需要 Docker：https://docs.docker.com/engine/install/"
docker info >/dev/null 2>&1 || die "Docker 没有运行，或当前用户没有权限（可以加 sudo，或把用户加入 docker 组）"
if docker compose version >/dev/null 2>&1; then DC=(docker compose); elif command -v docker-compose >/dev/null; then DC=(docker-compose)
else die "需要 docker compose 插件（或 docker-compose）"; fi
for t in openssl curl; do command -v $t >/dev/null || die "需要 $t"; done

dc() { (cd "$DIR/deploy" && "${DC[@]}" -p "$PROJECT" $(grep -qE '^DATABASE_URL=.*@db:5432/' .env 2>/dev/null && echo --profile selfhost) "$@"); }

# ---------- 日常命令 ----------
case "$CMD" in
  status)  [ -d "$DIR/deploy" ] || die "没有在 $DIR 找到安装"; dc ps; exit 0;;
  logs)    [ -d "$DIR/deploy" ] || die "没有在 $DIR 找到安装"; dc logs -f --tail 200 $LOGSVC; exit 0;;
  restart) [ -d "$DIR/deploy" ] || die "没有在 $DIR 找到安装"; dc restart; exit 0;;
  token)   [ -d "$DIR/deploy" ] || die "没有在 $DIR 找到安装"; t=$(dc exec -T app cat /data/setup/setup-token </dev/null 2>/dev/null || true)
           [ -n "$t" ] && echo "$t" || echo "没有令牌：已经初始化过，或 app 没在运行"; exit 0;;
  backup)  [ -d "$DIR/deploy" ] || die "没有在 $DIR 找到安装"; (cd "$DIR/deploy" && scripts/backup-now.sh) && say "备份完成（在 objects 数据卷 backups/ 下）"; exit 0;;
esac

# ---------- 卸载 ----------
if [ "$UNINSTALL" = 1 ]; then
  [ -d "$DIR/deploy" ] || die "没有在 $DIR 找到安装"
  if [ "$PURGE" = 1 ]; then
    ask c "将删除容器和全部数据卷（数据库、备份、证书），不可恢复。输入 yes 确认" ""
    [ "$c" = yes ] || die "已取消"
    dc --profile ops down -v --remove-orphans
    say "已删除容器和数据卷。配置文件仍在 $DIR/deploy/.env*，代码在 $DIR"
  else
    dc --profile ops down --remove-orphans
    say "已停止并删除容器；数据卷和配置都保留。重新运行安装脚本即可恢复"
  fi
  exit 0
fi

# ---------- 安装方式：拉镜像（默认）或本机构建 ----------
FRESH=1
[ -f "$DIR/deploy/.env" ] && FRESH=0
# 没有配置文件，但同名项目已经有容器或数据卷：再装会生成新密码，连不上原来的数据库
if [ "$FRESH" = 1 ]; then
  L=label=com.docker.compose.project=$PROJECT
  if [ -n "$(docker ps -aq --filter "$L")$(docker volume ls -q --filter "$L")" ]; then
    W=$(docker ps -a --filter "$L" --format '{{.Label "com.docker.compose.project.working_dir"}}' | head -1)
    die "$DIR 里没有安装，但这台机器上已有同名的 NovelGraph（项目 ${PROJECT}${W:+，目录 $W}），已停止，没有改动它。
  升级它：    ${W:+cd $W && scripts/upgrade.sh，或}用 --dir 指定原来的安装目录
  另装一套：  换一个项目名、目录和端口，例如 NG_PROJECT=ng2 … --dir /opt/ng2 --http-port 18681 --https-port 18644"
  fi
fi
getv() { grep -E "^$1=" "$DIR/deploy/.env" 2>/dev/null | tail -1 | cut -d= -f2- || true; }
OLDMODE=$(getv NG_INSTALL_MODE)
[ -z "$REF" ] || [ -z "$VERSION" ] || die "--ref 用于本机构建，--version 用于拉镜像，不能一起用"
if [ -n "$REF" ]; then [ "$MODE" != image ] || die "--ref 只能用于本机构建；拉镜像请用 --version"; MODE=build; fi
if [ -n "$VERSION" ]; then [ "$MODE" != build ] || die "--version 只能用于拉镜像；本机构建请用 --ref"; MODE=image; fi
MODE=${MODE:-${OLDMODE:-image}}
case "$MODE" in image|build) ;; *) die ".env 里的 NG_INSTALL_MODE 只能是 image 或 build";; esac
# 没指定仓库时沿用原来的；以前从 Gitee 装的（含旧管理命令里写死的地址）统一转到 GitHub
[ -n "$REPO" ] || REPO=$(git -C "$DIR" remote get-url origin 2>/dev/null || true)
case "$REPO" in ""|*gitee.com[:/]lifengdi/novel-graph*) REPO=$GITHUB;; esac

latest_version() { # 最新正式版。优先看 GitHub Release（镜像推完才会创建），不通时看仓库里的标签
  local u
  case "$REPO" in https://github.com/*)
    u=$(curl -fsSLI --retry 2 --connect-timeout 10 --max-time 15 -o /dev/null -w '%{url_effective}' "${REPO%.git}/releases/latest" 2>/dev/null || true)
    case "$u" in */releases/tag/v*) echo "${u##*/}"; return;; esac;;
  esac
  command -v git >/dev/null || return 0
  GIT_TERMINAL_PROMPT=0 git ls-remote --tags --refs "$REPO" 'v*' 2>/dev/null | sed 's|.*refs/tags/v||' | grep -E '^[0-9]+\.[0-9]+\.[0-9]+$' \
    | sort -t. -k1,1n -k2,2n -k3,3n | tail -1 | sed 's/^/v/' || true
}
if [ "$MODE" = image ]; then
  REGISTRY=${REGISTRY:-$(getv NG_REGISTRY)}; REGISTRY=${REGISTRY:-ghcr.io}
  EXPLICIT=$VERSION
  [ -n "$VERSION" ] || VERSION=$(latest_version)
  [ -n "$VERSION" ] || die "没有查到发布版本（仓库 ${REPO}）。可以用 --version 指定，或用 --build 在本机构建"
  case "$VERSION" in v*) ;; *) VERSION=v$VERSION;; esac
  REF=$VERSION
  # 先拉镜像再动代码和配置：拉不下来时现有安装保持原样
  pull_from() { # pull_from 镜像仓库：两个镜像都从同一个仓库拉
    APP_IMAGE=$1/lifengdi/novelgraph-app; WEB_IMAGE=$1/lifengdi/novelgraph-caddy
    say "拉取镜像 ${VERSION}（$1）"
    retry docker pull "$APP_IMAGE:$VERSION" </dev/null && retry docker pull "$WEB_IMAGE:$VERSION" </dev/null
  }
  reach() { curl -sS --retry 1 --connect-timeout 8 --max-time 12 -o /dev/null "$1" 2>/dev/null; }     # 有响应就算通，不看状态码
  OK=0
  if [ "$REGISTRY" != ghcr.io ]; then pull_from "$REGISTRY" && OK=1       # 自己指定的地址不替换
  else
    # 镜像内容在 pkg-containers 这个域名上，它不通时 docker pull 会卡很久，所以先探测
    if reach https://ghcr.io/v2/ && reach https://pkg-containers.githubusercontent.com/; then pull_from ghcr.io && OK=1
    else warn "ghcr.io 连不上"; fi
    [ "$OK" = 1 ] || { warn "改用加速站 ${MIRROR}（第三方，南京大学；不想用就加 --registry 指定别的，或用 --build）"; pull_from "$MIRROR" && OK=1; }
  fi
  [ "$OK" = 1 ] || die "拉取镜像 $VERSION 失败，没有改动现有安装。可能是版本号不对、刚发布还在打包（等几分钟再试），或网络不通：用 --registry 换镜像加速地址，或用 --build 在本机构建"
else
  REF=${REF:-master}
fi

# ---------- 获取或更新代码 ----------
fetch_tarball() { # 没有 git 时下载源码包（仅公开仓库）
  local base=${REPO%.git} tmp; tmp=$(mktemp -d)
  say "下载源码包 $base/repository/archive/$REF.tar.gz"
  curl -fsSL "$base/repository/archive/$REF.tar.gz" -o "$tmp/src.tgz" 2>/dev/null || retry curl -fsSL "$base/archive/$REF.tar.gz" -o "$tmp/src.tgz" \
    || die "下载失败：私有仓库请先安装 git 并配置访问权限，或用 --repo 指定可访问的地址"
  mkdir -p "$tmp/x" && tar -xzf "$tmp/src.tgz" -C "$tmp/x"
  local src; src=$(find "$tmp/x" -mindepth 1 -maxdepth 1 -type d | head -1)
  mkdir -p "$DIR"
  # 保留本机配置（.env、.env.ops 不在源码包里），其余覆盖
  (cd "$src" && tar -cf - .) | (cd "$DIR" && tar -xf -)
  rm -rf "$tmp"
}
if command -v git >/dev/null; then
  if [ -d "$DIR/.git" ]; then
    say "更新代码（${REF}）"
    git -C "$DIR" remote set-url origin "$REPO"
    fetch_ref() { # 设置 T
    # 依次按分支、标签、提交取（首次是浅克隆，只跟踪一个分支，所以写全 refspec）
    if [ "$MODE" = build ] && git -C "$DIR" fetch --tags --force --quiet origin "+refs/heads/$REF:refs/remotes/origin/$REF" 2>/dev/null; then T=origin/$REF
    elif git -C "$DIR" fetch --quiet origin "+refs/tags/$REF:refs/tags/$REF" 2>/dev/null; then T=refs/tags/$REF
    elif [ "$MODE" = build ] && git -C "$DIR" fetch --quiet origin "$REF"; then T=FETCH_HEAD
    else return 1; fi
    }
    retry fetch_ref || die "从 $REPO 获取 $REF 失败（网络不通或没有这个版本）。正在运行的服务没有改动，可以稍后重跑"
    T=$(git -C "$DIR" rev-parse "$T^{commit}")
    if [ "$MODE" = image ] && [ -z "$EXPLICIT" ] && [ "$T" != "$(git -C "$DIR" rev-parse HEAD)" ] && git -C "$DIR" merge-base --is-ancestor "$T" HEAD; then
      die "现在装的代码比最新正式版 $VERSION 还新，拉镜像会变成降级（数据库不会跟着回退），已停止。继续本机构建请加 --build；确实要换成这个版本请加 --version $VERSION"
    fi
    if [ -n "$(git -C "$DIR" status --porcelain --untracked-files=no)" ]; then
      warn "$DIR 有本地改动，已暂存为 stash（git -C $DIR stash list 查看）"
      git -C "$DIR" stash push --quiet -m "install.sh $(date +%F-%T)"
    fi
    git -C "$DIR" checkout --quiet --detach "$T"
  elif [ -e "$DIR" ] && [ -n "$(ls -A "$DIR" 2>/dev/null)" ] && [ ! -d "$DIR/deploy" ]; then
    die "$DIR 已存在且不是 NovelGraph 安装目录，换一个 --dir"
  elif [ -d "$DIR/deploy" ]; then
    fetch_tarball                        # 以前用源码包装的
  else
    say "下载代码 ${REPO}（${REF}）到 $DIR"
    git clone --quiet --depth 50 --branch "$REF" "$REPO" "$DIR" 2>/dev/null || retry git clone --quiet "$REPO" "$DIR" || die "git clone 失败"
    git -C "$DIR" checkout --quiet "$REF" || die "仓库 $REPO 里没有 $REF"
  fi
else
  fetch_tarball
fi
cd "$DIR/deploy"
VER=$(git -C "$DIR" describe --tags --always 2>/dev/null || echo "$REF")

# ---------- 首次安装：生成配置 ----------
if [ "$FRESH" = 1 ]; then
  if [ "$LOCAL" = 0 ] && [ -z "$DOMAIN" ]; then
    ask DOMAIN "站点域名（已解析到本机；只在本机试用请填 localhost）" "localhost"
    [ "$DOMAIN" = localhost ] && LOCAL=1
  fi
  if [ "$SELF" = 1 ] && [ -z "$DBHOST" ] && [ "$YES" = 0 ] && [ -r /dev/tty ]; then
    ask m "数据库：1) 自带 PostgreSQL 容器  2) 使用已有 PostgreSQL" "1"
    [ "$m" = 2 ] && { ask DBHOST "已有 PostgreSQL 的地址（私网 IP 或主机名）" ""; [ -n "$DBHOST" ] && SELF=0; }
  fi
  args=()
  [ "$LOCAL" = 1 ] && args+=(--local) || args+=(--domain "$DOMAIN")
  [ "$SELF" = 1 ] && args+=(--selfhost) || args+=(--db-host "$DBHOST")
  say "生成配置（随机密码与主密钥）"
  scripts/init.sh "${args[@]}" >/dev/null
  BIND=$([ "$LOCAL" = 1 ] && echo 127.0.0.1 || echo 0.0.0.0)
  [ -n "$HTTP_PORT" ] && sed -i.bak "s|^HTTP_BIND=.*|HTTP_BIND=$BIND:$HTTP_PORT|" .env
  [ -n "$HTTPS_PORT" ] && sed -i.bak "s|^HTTPS_BIND=.*|HTTPS_BIND=$BIND:$HTTPS_PORT|" .env
  rm -f .env.bak
  if [ "$PROXY" = 1 ]; then
    sed -i.bak -e "s|^SITE_ADDRESS=.*|SITE_ADDRESS=:80|" -e "s|^HTTP_BIND=.*|HTTP_BIND=127.0.0.1:${HTTP_PORT:-18680}|" \
        -e "s|^HTTPS_BIND=.*|HTTPS_BIND=127.0.0.1:${HTTPS_PORT:-18643}|" -e "s|^UPSTREAM_PROXIES=.*|UPSTREAM_PROXIES=172.16.0.0/12|" .env && rm -f .env.bak
    grep -q '^UPSTREAM_PROXIES=' .env || echo "UPSTREAM_PROXIES=172.16.0.0/12" >> .env
  fi
  sed -i.bak "s|^COMPOSE_PROJECT_NAME=.*|COMPOSE_PROJECT_NAME=$PROJECT|" .env && rm -f .env.bak
  if [ "$SELF" = 0 ]; then
    warn "使用已有数据库：请先在数据库里建好空库 novelgraph，并编辑 $DIR/deploy/.env.ops 的 SUPERUSER_DATABASE_URL 为主账号；托管库在各连接串末尾加 ?sslmode=verify-full"
    ask c "改好后按回车继续（Ctrl+C 退出，改完再运行本脚本）" ""
  fi
else
  say "已安装，执行升级（版本 ${VER}）"
  if [ "$BACKUP" = 1 ] && dc ps --status running --services 2>/dev/null | grep -q '^cron$'; then
    say "升级前备份数据库"
    scripts/backup-now.sh </dev/null >/dev/null 2>&1 && say "备份完成（在 objects 数据卷 backups/ 下）" || warn "备份没有成功，继续升级（可以 Ctrl+C 中止）"
  fi
fi

# ---------- 镜像来源写进 .env ----------
putv() { if grep -qE "^$1=" .env; then sed -i.bak "s|^$1=.*|$1=$2|" .env && rm -f .env.bak; else echo "$1=$2" >> .env; fi; }
putv NG_INSTALL_MODE "$MODE"
if [ "$MODE" = image ]; then
  putv NG_VERSION "$VERSION"; putv NG_APP_IMAGE "$APP_IMAGE"; putv NG_WEB_IMAGE "$WEB_IMAGE"; putv NG_REGISTRY "$REGISTRY"
else
  [ "$OLDMODE" != image ] || putv NG_VERSION 1.0          # 从拉镜像切回来：换回本机镜像的名字和版本
  putv NG_APP_IMAGE novelgraph/app; putv NG_WEB_IMAGE novelgraph/caddy
fi
unset NG_VERSION NG_APP_IMAGE NG_WEB_IMAGE               # 环境变量会盖过 .env，这里以 .env 为准

if [ "$MODE" = build ]; then
# 旧版用 Debian（APT_MIRROR），现在是 Alpine（APK_MIRROR）：配过国内 apt 源的沿用国内 apk 源
if grep -qE '^APT_MIRROR=.+' .env && ! grep -qE '^APK_MIRROR=.+' .env; then CN=1; fi
# 国内源：写进 .env（已有值不覆盖）；没配过国内源且 pypi.org 不通时自动启用
if [ "$CN" = 0 ] && ! grep -qE '^PIP_INDEX_URL=.+' .env && ! curl -fsS --max-time 5 -o /dev/null https://pypi.org/simple/pip/ 2>/dev/null; then
  warn "访问 pypi.org 很慢或不通，自动改用国内源（不想要就删掉 .env 里的 PIP_INDEX_URL、NPM_REGISTRY、APK_MIRROR）"; CN=1
fi
if [ "$CN" = 1 ]; then
  setv() { if grep -qE "^$1=.+" .env; then :; elif grep -qE "^$1=" .env; then sed -i.bak "s|^$1=.*|$1=$2|" .env && rm -f .env.bak; else echo "$1=$2" >> .env; fi; }
  setv PIP_INDEX_URL https://mirrors.aliyun.com/pypi/simple/
  setv NPM_REGISTRY https://registry.npmmirror.com
  setv APK_MIRROR https://mirrors.aliyun.com/alpine
  say "构建使用国内源（pip、apk：阿里云，npm：npmmirror）"
fi
fi

# ---------- 构建（或拉取）、迁移、启动 ----------
[ "$MODE" = image ] && say "迁移数据库、启动服务" || say "构建镜像、迁移数据库、启动服务（首次构建需要几分钟）"
scripts/upgrade.sh </dev/null

SITE=$(grep -E '^SITE_ADDRESS=' .env | cut -d= -f2-)
PORT=$(grep -E '^HTTPS_BIND=' .env | sed -E 's/.*:([0-9]+)$/\1/')
URL="https://$SITE$([ "${PORT:-443}" = 443 ] || echo ":$PORT")"
if [ "$SITE" = ":80" ]; then URL="http://127.0.0.1:$(grep -E '^HTTP_BIND=' .env | sed -E 's/.*:([0-9]+)$/\1/')"; fi
for i in $(seq 1 30); do curl -fsSk --max-time 3 "$URL/api/health" >/dev/null 2>&1 && break; sleep 2; done
if curl -fsSk --max-time 3 "$URL/api/health" >/dev/null 2>&1; then say "服务正常：$URL"; else warn "健康检查没通过，查看日志：cd $DIR/deploy && ${DC[*]} -p $PROJECT logs app caddy"; fi

# ---------- 安装管理命令 ----------
BIN=/usr/local/bin; [ -w "$BIN" ] || BIN=$HOME/.local/bin
NAME=$([ "$PROJECT" = novelgraph ] && echo novelgraph || echo "$PROJECT")
mkdir -p "$BIN"
cat > "$BIN/$NAME" <<EOF
#!/usr/bin/env bash
# NovelGraph 管理命令（由 install.sh 生成）：$NAME upgrade|status|logs [服务]|backup|restart|uninstall [--purge]
t=\$(mktemp); cp "$DIR/install.sh" "\$t"
NG_DIR="$DIR" NG_PROJECT="$PROJECT" NG_REPO="$REPO" bash "\$t" "\${@:-upgrade}"; rc=\$?; rm -f "\$t"; exit \$rc
EOF
chmod +x "$BIN/$NAME"
case ":$PATH:" in *":$BIN:"*) ;; *) warn "$BIN 不在 PATH 里，管理命令请用全路径 $BIN/$NAME";; esac

if [ "$FRESH" = 1 ]; then
  TOKEN=$(dc exec -T app cat /data/setup/setup-token </dev/null 2>/dev/null || true)
  cat <<MSG

安装完成。
  打开：      $([ "$SITE" = ":80" ] && echo "https://${DOMAIN}/setup（先按 $DIR/deploy/nginx.conf.example 配好 Nginx 转发到 ${URL}）" || echo "$URL/setup")
  初始化令牌：${TOKEN:-（没取到，运行：cd $DIR/deploy && ${DC[*]} -p $PROJECT logs app | grep 初始化令牌）}
  配置文件：  $DIR/deploy/.env、.env.ops（权限 600；SERVER_MASTER_KEYS 请另外备份，丢失后两步验证无法使用）
  升级：      $NAME upgrade
  其它：      $NAME status | logs [app] | backup | restart | token（取初始化令牌）
  卸载：      $NAME uninstall（保留数据），或 $NAME uninstall --purge（删除数据）
MSG
else
  say "升级完成（${VER}）"
  TOKEN=$(dc exec -T app cat /data/setup/setup-token </dev/null 2>/dev/null || true)
  [ -n "$TOKEN" ] && say "还没有初始化：打开 $([ "$SITE" = ":80" ] && echo "https://<你的域名>" || echo "$URL")/setup，初始化令牌：$TOKEN"
fi
