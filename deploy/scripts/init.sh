#!/usr/bin/env bash
# 生成 deploy/.env 与 deploy/.env.ops：随机角色密码、服务端主密钥、指标令牌。已存在则拒绝覆盖。
# 用法：scripts/init.sh --domain novel.example.com [--selfhost] [--db-host HOST] [--local]
#   --selfhost  使用 compose 自带数据库（连接串指向 db:5432）
#   --db-host   托管库私网地址（默认 db；托管库还需自行补 ?sslmode=verify-full，并先建库）
#   --local     本机试验：域名 localhost，端口绑 127.0.0.1:18680/18643
set -euo pipefail
cd "$(dirname "$0")/.."
DOMAIN=novel.example.com; DBHOST=db; SELF=0; LOCAL=0
while [ $# -gt 0 ]; do case "$1" in
  --domain) DOMAIN=$2; shift 2;; --db-host) DBHOST=$2; shift 2;;
  --selfhost) SELF=1; shift;; --local) LOCAL=1; shift;;
  *) echo "未知参数 $1" >&2; exit 2;; esac; done
[ -e .env ] || [ -e .env.ops ] && { echo ".env 或 .env.ops 已存在，不覆盖（删除后重试）" >&2; exit 1; }
command -v openssl >/dev/null || { echo "需要 openssl" >&2; exit 2; }
[ "$SELF" = 1 ] && DBHOST=db
[ "$LOCAL" = 1 ] && DOMAIN=localhost
rnd() { openssl rand -hex 16; }
P_APP=$(rnd); P_AUTH=$(rnd); P_MIG=$(rnd); P_CRON=$(rnd); P_BAK=$(rnd); P_SU=$(rnd)
MASTER="1:$(openssl rand -base64 32)"; METRICS=$(openssl rand -hex 24)
DB=novelgraph
sed -e "s|^SITE_ADDRESS=.*|SITE_ADDRESS=$DOMAIN|" \
    -e "s|novel_app:CHANGE_ME@db:5432|novel_app:$P_APP@$DBHOST:5432|g" \
    -e "s|novel_auth:CHANGE_ME@db:5432|novel_auth:$P_AUTH@$DBHOST:5432|" \
    -e "s|novel_cron:CHANGE_ME@db:5432|novel_cron:$P_CRON@$DBHOST:5432|" \
    -e "s|novel_backup:CHANGE_ME@db:5432|novel_backup:$P_BAK@$DBHOST:5432|" \
    -e "s|^SERVER_MASTER_KEYS=.*|SERVER_MASTER_KEYS=$MASTER|" \
    -e "s|^METRICS_TOKEN=.*|METRICS_TOKEN=$METRICS|" \
    -e "s|^POSTGRES_PASSWORD=.*|POSTGRES_PASSWORD=$P_SU|" \
    .env.example > .env
if [ "$LOCAL" = 1 ]; then
  sed -i.bak -e "s|^HTTP_BIND=.*|HTTP_BIND=127.0.0.1:18680|" -e "s|^HTTPS_BIND=.*|HTTPS_BIND=127.0.0.1:18643|" .env && rm -f .env.bak
fi
sed -e "s|postgres:CHANGE_ME@db:5432|postgres:$P_SU@$DBHOST:5432|" \
    -e "s|novel_migrator:CHANGE_ME@db:5432|novel_migrator:$P_MIG@$DBHOST:5432|" \
    -e "s|^NG_ROLE_PASSWORDS=.*|NG_ROLE_PASSWORDS=novel_app=$P_APP,novel_auth=$P_AUTH,novel_migrator=$P_MIG,novel_cron=$P_CRON,novel_backup=$P_BAK|" \
    .env.ops.example > .env.ops
chmod 600 .env .env.ops
cat <<MSG
已生成 deploy/.env 和 deploy/.env.ops（权限 600，不要提交到 git）。
$([ "$SELF" = 1 ] && echo "数据库：自带 db 容器（超级用户密码在 .env 的 POSTGRES_PASSWORD）。" || echo "数据库：$DBHOST。托管库请先在控制台建好库 $DB，在 .env/.env.ops 的连接串里补 ?sslmode=verify-full，并把 .env.ops 的 SUPERUSER_DATABASE_URL 改成托管库主账号。")

下一步：
  1. 编辑 .env：BACKUP_AGE_RECIPIENT（age-keygen 生成，私钥离线保管）；确认 SITE_ADDRESS=$DOMAIN 已解析到本机，80/443 可达
  2. scripts/upgrade.sh          构建镜像、迁移、启动（首次部署也用它）
  3. docker compose logs app | grep 初始化令牌     取一次性初始化令牌，浏览器打开 https://$DOMAIN/setup
MSG
