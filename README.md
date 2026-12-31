# NovelGraph

面向长篇小说作者的设定管理与创作辅助系统：人物、地点、势力、物品等设定以图谱组织，按章节时间切片；正文在浏览器里端到端加密，服务端只存密文；AI 抽取、问答与检索由用户自己电脑上的本地 Worker（Ollama）完成。

技术方案：`../docs/02_技术方案.md`（v2.5）。开发约定：[`docs/dev/DEVPLAN.md`](docs/dev/DEVPLAN.md)。部署与运维：[`docs/dev/deploy.md`](docs/dev/deploy.md)。


## 一键安装 / 升级（Docker）

```bash
# 安装：会询问域名和数据库。默认拉取 GitHub 上发布好的镜像
curl -fsSL https://raw.githubusercontent.com/lifengdi/NovelGraph/master/install.sh | bash
```

`raw.githubusercontent.com` 连不上（国内常见）时，换成 CDN 地址，内容相同，可能晚几小时更新：

```bash
curl -fsSL https://cdn.jsdelivr.net/gh/lifengdi/NovelGraph@master/install.sh | bash
```

装好后用 `novelgraph` 命令管理（配置与数据都保留）：

```bash
novelgraph upgrade             # 升级到最新正式版（升级前自动备份）
novelgraph upgrade --version v1.1.0  # 换到指定版本
novelgraph upgrade --build     # 改用本机构建（之后一直沿用，--image 切回）
novelgraph status              # 查看容器状态
novelgraph logs app            # 看日志
novelgraph backup              # 立即备份
novelgraph restart             # 重启
novelgraph token               # 查看初始化令牌（初始化前有效）
novelgraph uninstall [--purge] # 卸载（--purge 连数据一起删）
```

### 拉镜像还是本机构建

| | 拉镜像（默认） | 本机构建（`--build`） |
|---|---|---|
| 装的是 | 最新正式版，或 `--version` 指定的版本 | `master` 最新代码，或 `--ref` 指定的分支、标签、提交 |
| 镜像来源 | `ghcr.io/lifengdi/novelgraph-app`、`novelgraph-caddy`（amd64 / arm64） | 在本机构建，首次需要几分钟 |

选过的方式记在 `deploy/.env` 的 `NG_INSTALL_MODE`，以后 `novelgraph upgrade` 沿用。

- **以前装好的环境**（都是本机构建）：用上面的安装命令重新跑一次，就会换成拉镜像，数据和配置保留；想继续本机构建就加 `--build`。不要用旧的 `novelgraph upgrade` 来切换，它运行的还是旧脚本。
- **ghcr.io 慢或不通**：连不上时脚本自动改用南京大学的加速站 `ghcr.nju.edu.cn`；能连但很慢时用 `--registry ghcr.nju.edu.cn` 或别的加速地址（会记住），或用 `--build`。
- **换回旧版本**只会换程序，数据库迁移不会回退，换之前先备份。

### 安装参数

参数写在 `bash -s --` 后面：`curl -fsSL <install.sh 地址> | bash -s -- <参数>`。没给的参数会在终端里询问，加 `-y` 则全用默认值。

| 参数 | 说明 | 默认 |
|---|---|---|
| `--domain HOST` | 站点域名，需已解析到本机；Caddy 用它自动申请 HTTPS 证书 | 询问，回车为 localhost |
| `--local` | 本机试用：域名 localhost，只监听 127.0.0.1:18680 / 18643 | 否 |
| `--selfhost` | 使用自带的 PostgreSQL 容器 | 是 |
| `--db-host HOST` | 使用已有的 PostgreSQL（私网地址），需先建好空库 `novelgraph` | 否 |
| `--behind-nginx` | 前面已有 Nginx：只走 HTTP 并绑 127.0.0.1:18680，证书由 Nginx 管 | 否 |
| `--http-port N` | HTTP 端口 | 80（`--local`、`--behind-nginx` 为 18680） |
| `--https-port N` | HTTPS 端口 | 443（`--local`、`--behind-nginx` 为 18643） |
| `--image` | 拉取发布好的镜像 | 是 |
| `--version VER` | 拉镜像时安装的版本，例如 `v1.1.0` | 最新正式版 |
| `--registry HOST` | 镜像仓库地址，可换成加速地址 | `ghcr.io` |
| `--build` | 下载代码，在本机构建镜像 | 否 |
| `--cn` | 本机构建时用国内源：pip、apk 用阿里云，npm 用 npmmirror | 连不上 pypi.org 时自动开启 |
| `--dir DIR` | 安装目录 | root 为 `/opt/novelgraph`，普通用户为 `~/novelgraph` |
| `--ref REF` | 本机构建用的分支、标签或提交；给了它就等于 `--build` | `master` |
| `--repo URL` | 代码仓库；私有仓库用 SSH 地址，并先配好 SSH 访问 | `https://github.com/lifengdi/NovelGraph.git` |
| `--no-backup` | 升级前不备份 | 否 |
| `-y`, `--yes` | 不询问，全用默认值 | 否 |

域名、数据库、端口、Nginx 这些参数只在首次安装时生效，会写进 `deploy/.env`。以后要改，就编辑 `.env`，再运行 `novelgraph restart`。

也可以用环境变量：`NG_DIR`（安装目录）、`NG_REF`（分支，等于 `--ref`）、`NG_VERSION`（等于 `--version`）、`NG_REGISTRY`（等于 `--registry`）、`NG_REPO`（仓库）、`NG_PROJECT`（compose 项目名，同一台机器装多套时用，默认 `novelgraph`；管理命令也会用这个名字）。

### 安装示例

```bash
URL=https://raw.githubusercontent.com/lifengdi/NovelGraph/master/install.sh

# 公网服务器，自带数据库，Caddy 自动申请证书（80、443 端口要能从外面访问）
curl -fsSL $URL | bash -s -- --domain novel.example.com --selfhost -y

# 本机试用，装好后打开 https://localhost:18643
curl -fsSL $URL | bash -s -- --local -y

# 前面已有 Nginx：Nginx 转发到 127.0.0.1:18680，配置见 deploy/nginx.conf.example
curl -fsSL $URL | bash -s -- --domain novel.example.com --behind-nginx -y

# 使用已有 PostgreSQL（安装中途会提示你改 .env.ops 的主账号连接串）
curl -fsSL $URL | bash -s -- --domain novel.example.com --db-host 10.0.0.5

# 国内服务器，本机构建并强制用国内源，换一个端口
curl -fsSL $URL | bash -s -- --domain novel.example.com --build --cn --https-port 8443

# 装到指定目录，安装指定版本
curl -fsSL $URL | bash -s -- --domain novel.example.com --dir /data/novelgraph --version v1.1.0

# 自己的私有仓库，本机构建
curl -fsSL $URL | bash -s -- --domain novel.example.com --build --repo git@github.com:<你的账号>/<仓库>.git

# 同一台机器再装一套（换目录、项目名和端口）
curl -fsSL $URL | NG_PROJECT=ng2 bash -s -- --dir /opt/ng2 --domain ng2.example.com --behind-nginx --http-port 18681 --https-port 18644 -y
```

升级、卸载也可以不用 `novelgraph` 命令，直接用安装脚本：

```bash
curl -fsSL $URL | bash                            # 升级，等于 novelgraph upgrade
curl -fsSL $URL | bash -s -- upgrade --no-backup  # 升级前不备份
curl -fsSL $URL | bash -s -- uninstall --purge    # 卸载并删除数据（会要求输入 yes 确认，不可恢复）
```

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
.venv/bin/python -m ops.cron                      # 定时任务：大的 Markdown / zip 导入、大的导出、备份都靠它，不启动会一直排队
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
