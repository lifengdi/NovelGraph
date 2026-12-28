# 供其他脚本 source：定位 deploy 目录，选择 compose 命令。
DEPLOY_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$DEPLOY_DIR"
if docker compose version >/dev/null 2>&1; then DC=(docker compose); elif command -v docker-compose >/dev/null; then DC=(docker-compose); else echo "需要 docker compose" >&2; exit 2; fi
# 自带数据库时（.env 里连接串指向 db:5432）自动带上 selfhost profile
if grep -qE '^DATABASE_URL=.*@db:5432/' .env 2>/dev/null; then DC+=(--profile selfhost); fi
need_env() { [ -f .env ] && [ -f .env.ops ] || { echo "缺少 .env / .env.ops，先运行 scripts/init.sh" >&2; exit 2; }; }
