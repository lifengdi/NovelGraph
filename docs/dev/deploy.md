# 部署与运维手册

依据技术方案 9（部署）、12（运维）、18.1（网关路由）、6.3（CSP）。所有文件在 `deploy/`，命令在该目录执行。

## 1. 组件

| 服务 | 说明 |
|---|---|
| `caddy` | 80/443，自动 TLS；静态前端（SPA 回退）；`/api/*` → app；`/worker/ws`、`/api/v1/worlds/*/ai/ask`、`/api/v1/worlds/*/ai/search-body` → ws-gateway（SSE 关闭缓冲）；安全头；指标只放行内网 |
| `app` | gunicorn + UvicornWorker × 2，端口 8000 |
| `ws-gateway` | 单实例单 worker，端口 8001（不能 scale） |
| `cron` | `python -m ops.cron`：租约回收、清除世界/注销、导出导入、**备份任务**（pg_dump + age）、每日/每月清理 |
| `migrate` | profile `ops`：`ops.bootstrap_db`（幂等）→ `alembic upgrade head` |
| `restore-drill` | profile `ops`：恢复演练 |
| `db` | profile `selfhost`：`pgvector/pgvector:pg17`，只在内部网络，不映射端口 |

镜像（本机构建时叫 `novelgraph/app`、`novelgraph/caddy`；发布版是 `ghcr.io/lifengdi/novelgraph-app`、`novelgraph-caddy`，由 `.env` 的 `NG_APP_IMAGE` / `NG_WEB_IMAGE` / `NG_VERSION` 决定）：`novelgraph/app`（`backend/Dockerfile`，python:3.12-alpine3.22，含 postgresql17-client、age，非 root uid 10001）被 app/gateway/cron/migrate/restore-drill 共用；`novelgraph/caddy`（`deploy/Dockerfile.caddy`，node:22 + pnpm build → caddy:2）。

数据卷：`caddy_data`（证书）、`objects`（对象存储 `/data/objects`，导出和备份在这里）、`setup`（`/data/setup/setup-token`）、`pgdata`（仅自建库）。

> 若本机没有 `docker compose` 插件，脚本会自动回退 `docker-compose`。

## 2. 首次部署

前置：一台能访问 Docker Hub 的主机，80/443 对公网开放，域名 A 记录已指向它。

```bash
cd deploy
scripts/init.sh --domain novel.example.com --selfhost
#   托管库：scripts/init.sh --domain novel.example.com --db-host <私网地址>（见第 3 节）
#   本机试验：scripts/init.sh --local --selfhost（localhost，端口 127.0.0.1:18680/18643）
```

`init.sh` 生成 `.env`（运行时变量）和 `.env.ops`（仅 migrate/restore-drill 使用的超级用户与 migrator 连接串、角色密码），权限 600，已存在不覆盖。变量说明见 `.env.example`。必改/必看：

- `SERVER_MASTER_KEYS`：`1:$(openssl rand -base64 32)`，丢了会导致已启用的 TOTP 无法验证，务必备份。轮换：把新的 `2:…` 写在最前面，旧的保留在后面。
- `COOKIE_SECURE=true`（HTTP 内网试验才改 false）。
- `TRUSTED_PROXIES`：必须等于 caddy 的内网地址（`CADDY_IP`，默认 172.29.0.2，compose 里固定）。App 只在请求来自该地址时采信 `X-Forwarded-For`；代码按精确 IP 比较，不支持网段。
- `BACKUP_AGE_RECIPIENT`：`age-keygen -o backup.key`，公钥填这里，私钥离线保管。留空则备份不加密。
- `METRICS_TOKEN`：非空则 `/api/v1/metrics` 接受 `Authorization: Bearer`；Caddy 另外只允许内网来源访问（`/api/metrics`、`/api/v1/metrics`）。

然后：

```bash
scripts/upgrade.sh          # build → 起 db → migrate → 起 app/ws-gateway/cron/caddy
docker compose logs app | grep 初始化令牌     # 一次性初始化令牌（也在 setup 卷的 setup-token 文件）
```

浏览器打开 `https://<域名>/setup`，填令牌、管理员用户名、密码（≥10 位）。令牌用后即删。

## 3. 托管 PostgreSQL 注意事项

- 版本 16/17，与 App 在同一私有网络，**不开公网地址**；连接串 `?sslmode=verify-full`（托管商 CA 证书需挂进容器并加 `&sslrootcert=/path`，在 compose 里给 app/cron/ws-gateway/migrate 加 volume）。
- **先在控制台建库，再连到这个库执行 bootstrap**：`REVOKE TEMPORARY` 用 `current_database()`，扩展也建在当前库。`.env.ops` 的 `SUPERUSER_DATABASE_URL` 指向目标库的主账号。`migrate` 服务会先跑 `ops.bootstrap_db`（建 7 个角色、`ALTER ROLE … SET role`、vector、btree_gist）。
- 5 个登录角色密码由 `NG_ROLE_PASSWORDS` 设置，必须与 `.env` 连接串一致（`init.sh` 保证）。
- ws-gateway 的 `DATABASE_URL_DIRECT` 必须直连库（LISTEN/NOTIFY）；若 `DATABASE_URL` 走 PgBouncer（事务模式），两者要分开配置。
- 托管 PITR 保留 14 天；另有每日 03:00 的 pg_dump 备份（见 4）。
- 托管库通常不给真正的超级用户：bootstrap 能否成功取决于主账号是否能 CREATE ROLE、CREATE EXTENSION（见第 7 节第 1 周验证清单）。

## 4. 备份与恢复演练

- cron 每天 03:00 建一条 `kind=backup` 的 job 并执行：`pg_dump -Fc --enable-row-security`（`novel_backup`），配了 `BACKUP_AGE_RECIPIENT` 则 age 加密，写到 `objects` 卷 `backups/<job>.dump(.age)`。没装 age 却配了公钥时任务失败，不写明文。失败会通知管理员。
- 立即备份：`scripts/backup-now.sh`。
- 把备份拷到**另一个桶/另一台机器**：`docker compose cp cron:/data/objects/backups ./backups-copy`（或对 objects 卷做外部同步）。age 私钥不放在服务器上。
- **恢复演练**（第 1 周做一次，之后每月）：

```bash
AGE_IDENTITY_FILE=/path/to/backup.key scripts/restore-drill.sh      # 取最新备份；BACKUP_FILE=… 可指定
```

流程：建临时库 → 超级用户 bootstrap → pg_restore → CI 守卫（必须 0 行）→ 校验查询 → 删临时库。`SUPERUSER_DATABASE_URL` 取自 `.env.ops`（自动换成 postgres 维护库）。

- **真实灾难恢复**：新实例上 ① 先 `CREATE DATABASE`；② 连到该库以超级用户跑 bootstrap（`SUPERUSER_DATABASE_URL=… python -m ops.bootstrap_db`；库级权限不在 dump 里）；③ `age -d -i backup.key` 解密后 `pg_restore --no-owner --role=novel_owner -d <库> file.dump`；④ 跑 `sql/ci_guard.sql` 确认 0 行；⑤ `alembic upgrade head`。

## 5. 升级

```bash
install.sh / novelgraph upgrade            # 推荐：取最新正式版，更新代码和 .env，再调用下面的脚本
scripts/upgrade.sh                         # 按 .env 的 NG_INSTALL_MODE 拉取（image）或本机构建（build）；--pull / --build 只改这一次
```

顺序：构建/拉取 → 确保 db → `migrate`（迁移必须向后兼容一个版本）→ `up -d --wait app` → 重建 ws-gateway、cron、caddy。ws-gateway 重启时 Worker 按指数退避重连，进行中的问答提示重试。回滚：拉镜像的用 `novelgraph upgrade --version <旧版本>`，本机构建的用 `--ref <旧标签>`（迁移不自动回退，需先评估）。

### 发布新版本

`.github/workflows/release.yml`：推送 `v1.2.3` 格式的标签（或在 GitHub 上用这样的标签新建 Release）就会构建 amd64 / arm64 镜像，推到 GHCR，最后创建 Release。

```bash
git tag -a v1.1.0 -m "v1.1.0" && git push github v1.1.0 && git push origin v1.1.0   # github = GitHub 仓库，origin = Gitee
```

- 标签也要推到 Gitee，否则用 `--repo` 指向 Gitee 的安装找不到对应代码。
- `v1.2.3-rc1` 这种带 `-` 的是预发布：不更新 `latest`，`install.sh` 默认也不会装它。
- 首次发布后到 GitHub 的 Packages 页面确认两个包是 Public，否则别人拉取要登录。
- 打包失败可以在 Actions 页面重跑，或用 Run workflow 填标签重新打包。

## 6. 发布清单与 SRI（6.2 R2）

`Dockerfile.caddy` 构建时生成 `/srv/manifest.json`：版本、每个前端文件的 `sha256`（hex）与 `integrity`（sha384 SRI）、大小。取出并签名发布：

```bash
curl -s https://<域名>/manifest.json -o manifest.json     # 或 docker run --rm novelgraph/caddy:1.0 cat /srv/manifest.json
```

用户可对照自己从源码构建的 `dist` 逐文件核对。注意：manifest 由同一台服务端提供，**必须在带外（签名、公开仓库）发布才有意义**。构建用 `pnpm install --frozen-lockfile`，但是否逐字节可复现尚未验证。

## 7. 第 1 周要在真实环境验证的事项

| # | 事项 | 怎么验证 | 失败时 |
|---|---|---|---|
| 1 | 托管 PG 上 `REVOKE TEMPORARY`、`btree_gist`/`vector` 扩展、`ALTER ROLE … SET role`、`session_user` 判断 | 在托管库跑 bootstrap + 迁移 + `sql/ci_guard.sql` + `backend/tests/sql` 里与角色有关的用例；确认 novel_migrator/novel_cron 登录后 `current_user = novel_owner` 而 `session_user` 不变，维护判断仍成立 | 托管商不允许 `ALTER ROLE SET`：改在迁移里显式 `SET ROLE`（env.py 已有），并复核依赖 `session_user` 的函数 |
| 2 | PgBouncer 事务模式 | `DATABASE_URL`/`AUTH_DATABASE_URL` 走 PgBouncer；检查 `set_config('app.user_id', …, true)` 事务内生效、无会话级状态泄漏（`app/db.py` 已设 `prepare_threshold=None`，仍要实测）；网关用 `DATABASE_URL_DIRECT` 直连 LISTEN | 关闭 prepared statements，或让 App 直连 |
| 3 | WebCrypto 与 Python 互通 | 用 `docs/dev/crypto_vectors.json` 在浏览器（vitest/真实浏览器）和 Worker（`worker pytest`）各跑一遍；再做一次「浏览器加密 → Worker 解密 → Worker 回密文 → 浏览器解」的真实往返 | 以向量为准修实现 |
| 4 | age | `scripts/backup-now.sh` 产出 `.age`，离线用私钥解密，`pg_restore` 成功；`restore-drill.sh` 通过 | — |
| 5 | Ollama `num_ctx` 与首字延迟 | Mac 上 `qwen3:8b` 在目标 `num_ctx` 下问答首字延迟、内存占用；`bge-m3` 嵌入吞吐；长上下文是否被静默截断 | 调小 `num_ctx` 或换小模型（18.3） |
| 6 | 反代与 SSE | 经 Caddy 的 `/ai/ask` 流式输出逐块到达（不缓冲）；`/worker/ws` 长连接空闲 10 分钟不断；`X-Forwarded-For` 后 App 看到的是真实客户端 IP | 检查 Caddy `flush_interval`/超时与前置负载均衡器 |
| 7 | TLS、HSTS、CSP | 公网域名自动签发成功；浏览器控制台无 CSP 报错（Naive UI 样式、Leaflet、argon2 wasm） | 调整 `Caddyfile` 的 CSP |

## 8. Worker 在 Mac 上安装

```bash
brew install ollama
ollama pull qwen3:8b
ollama pull bge-m3
pipx install ./worker                      # 在仓库根目录；发布后可 pipx install novelgraph-worker
novelgraph-worker login https://novel.example.com   # 提示输入网页「个人设置→设备」生成的设备令牌与加密口令，令牌/私钥存钥匙串
novelgraph-worker install-service          # 生成 launchd plist 并打印 launchctl 命令（不自动加载，按提示执行）
novelgraph-worker status                   # 检查配置与钥匙串
```

## 9. 日常运维

- 健康检查：`curl -k https://<域名>/api/health`；网关 `docker compose exec ws-gateway python -c "import urllib.request;print(urllib.request.urlopen('http://127.0.0.1:8001/api/health').read())"`。
- 指标：容器内网 `http://app:8000/api/v1/metrics`，带 `Authorization: Bearer $METRICS_TOKEN`。
- 手动跑一轮定时任务：`docker compose run --rm --no-deps cron python -m ops.cron --once --all`。
- 日志：`docker compose logs -f app ws-gateway cron caddy`。

## 10. 前面用 Nginx

Nginx 管域名和证书，Caddy 只走 HTTP 并只绑本机。示例配置见 `deploy/nginx.conf.example`（WebSocket、SSE 关缓冲、上传 25 MB、指标 403 都已写好）。`.env` 改：

```
SITE_ADDRESS=:80
HTTP_BIND=127.0.0.1:18680
HTTPS_BIND=127.0.0.1:18643
UPSTREAM_PROXIES=172.16.0.0/12
```

然后 `scripts/upgrade.sh`。`UPSTREAM_PROXIES` 让 Caddy 采信 Nginx 传来的 `X-Forwarded-For`，App 才能看到真实客户端 IP（登录限流按 IP）。
