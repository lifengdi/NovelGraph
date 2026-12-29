# NovelGraph

面向长篇小说作者的设定管理与创作辅助系统：人物、地点、势力、物品等设定以图谱组织，按章节时间切片；正文在浏览器里端到端加密，服务端只存密文；AI 抽取、问答与检索由用户自己电脑上的本地 Worker（Ollama）完成。

技术方案：`../docs/02_技术方案.md`（v2.5）。开发约定：[`docs/dev/DEVPLAN.md`](docs/dev/DEVPLAN.md)。部署与运维：[`docs/dev/deploy.md`](docs/dev/deploy.md)。


## 一键安装 / 升级（Docker）

```bash
# 安装（域名已解析到本机，自带数据库）
curl -fsSL https://gitee.com/lifengdi/novel-graph/raw/master/install.sh | bash -s -- --domain novel.example.com --selfhost
# 本机试用
curl -fsSL https://gitee.com/lifengdi/novel-graph/raw/master/install.sh | bash -s -- --local
# 前面已有 Nginx（Nginx 管证书，转发到 127.0.0.1:18680，配置见 deploy/nginx.conf.example）
curl -fsSL https://gitee.com/lifengdi/novel-graph/raw/master/install.sh | bash -s -- --domain novel.example.com --selfhost --behind-nginx
# 使用已有 PostgreSQL
curl -fsSL https://gitee.com/lifengdi/novel-graph/raw/master/install.sh | bash -s -- --domain novel.example.com --db-host 10.0.0.5
# 升级：再运行一次（保留配置与数据，升级前自动备份）
curl -fsSL https://gitee.com/lifengdi/novel-graph/raw/master/install.sh | bash
# 卸载：--uninstall（保留数据）；--uninstall --purge（删除数据）
```

国内服务器加 `--cn`（pip、npm、apt 改用国内源；访问 pypi.org 不通时也会自动切换）。

其他参数：`--dir`、`--ref`、`--repo`、`--http-port`、`--https-port`、`--no-backup`、`-y`，见 `install.sh` 开头注释。私有仓库请用 `--repo git@gitee.com:lifengdi/novel-graph.git`，并先配置好 SSH 访问。

## 目录

```
backend/    Python 3.12，FastAPI App、ws-gateway、ops（bootstrap_db / cron / backup / restore_drill）、Alembic、原始 SQL
frontend/   Vue 3 + TypeScript + Vite + Pinia + Naive UI
worker/     本地 Worker（Python 包 novelgraph-worker，连接云端并调用本机 Ollama）
deploy/     docker-compose、Caddyfile、Dockerfile.caddy、.env 模板、运维脚本
docs/dev/   开发文档（DEVPLAN、加密格式、Worker 接口、部署）
```

## 快速开始：开发环境

需要 Python 3.12、Node 22 + pnpm、Docker。

```bash
# 1. 开发数据库（pgvector/pgvector:pg17，端口 127.0.0.1:55432，库 novelgraph）；已有容器 ng-dev 时直接用
# 2. 后端
cd backend
python3.12 -m venv .venv && .venv/bin/pip install -e '.[dev]' 2>/dev/null || .venv/bin/pip install -r <(.venv/bin/python -c "import tomllib;print('\n'.join(tomllib.load(open('pyproject.toml','rb'))['project']['dependencies']))")
set -a; . ./.env.dev; set +a                      # SUPERUSER_DATABASE_URL / NG_ROLE_PASSWORDS / MIGRATOR_DATABASE_URL
.venv/bin/python -m ops.bootstrap_db && .venv/bin/alembic upgrade head
.venv/bin/uvicorn app.main:app --port 8000        # 首次启动在日志里打印一次性初始化令牌
.venv/bin/uvicorn gateway.main:app --port 8001    # ws-gateway（问答 SSE、Worker WebSocket）
# 3. 前端（5173；/api → 8000，问答与 /worker → 8001）
cd ../frontend && pnpm install && pnpm dev
# 4. Worker（可选）
cd ../worker && python3.12 -m venv .venv && .venv/bin/pip install -e '.[test]'
```

数据库连接默认值见 `backend/app/config.py`（开发库 `novel_app:dev_app@127.0.0.1:55432/novelgraph` 等）。

## 快速开始：生产部署

```bash
cd deploy
scripts/init.sh --domain novel.example.com --selfhost   # 生成 .env / .env.ops（随机密码与主密钥）；托管库去掉 --selfhost
scripts/upgrade.sh                                      # 构建镜像、迁移、启动
docker compose logs app | grep 初始化令牌               # 取一次性令牌，浏览器打开 https://novel.example.com/setup
```

完整步骤、托管 PostgreSQL 注意事项、备份恢复、升级、Worker 安装见 [`docs/dev/deploy.md`](docs/dev/deploy.md)。

## 测试

```bash
# 后端（每位开发者用不同的 NG_TEST_DB，conftest 会删建该库并跑全部迁移）
cd backend && NG_TEST_DB=ngt_me .venv/bin/python -m pytest -q
# 数据库层 SQL 用例（临时容器 ng-sqltest，不映射端口）
backend/tests/sql/run.sh
# Worker
cd worker && .venv/bin/python -m pytest -q
# 前端
cd frontend && pnpm build && pnpm vitest run        # build 含 vue-tsc 类型检查
```

## 协作

不要把 `.env`、`.env.ops`、`*.dump`、age 私钥提交到 git。
