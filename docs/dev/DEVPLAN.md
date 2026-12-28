# NovelGraph 一期开发约定（所有开发者必读）

依据：`/Users/bjsttlp176/WorkSpace/ClaudeProject/novelgraph/docs/02_技术方案.md`（v2.4）+ `backend/sql/008_round6.sql`（第 6 轮整改），
界面以 `/Users/bjsttlp176/WorkSpace/ClaudeProject/novelgraph/demo/`（`index.html` + `app1–11.js` + `style.css`）为准。

## 1. 目录

```
novel-graph/
├─ backend/                 Python 3.12，FastAPI
│  ├─ sql/                  原始 SQL（迁移的唯一来源，按编号执行）
│  ├─ migrations/           Alembic：每个 revision 执行一个 sql 文件（新迁移：sql/009_xxx.sql + versions/0009_xxx.py）
│  ├─ app/
│  │  ├─ main.py            自动挂载 app/routers/*.py 里的 `router`（前缀 /api/v1）——新模块不用改 main.py
│  │  ├─ config.py db.py errors.py security.py deps.py crud.py   公共基础设施（只追加，不改已有函数签名）
│  │  ├─ routers/           一个模块一个文件
│  │  └─ services/          业务逻辑（seed.py：修仙预设）
│  ├─ gateway/              ws-gateway（单实例）：Worker WebSocket、问答 SSE、LISTEN/NOTIFY
│  ├─ ops/                  bootstrap_db、cron、backup、restore_drill、admin CLI
│  └─ tests/                pytest（ASGI 直调）；tests/sql/ 是数据库层 SQL 用例
├─ worker/                  本地 Worker（Python 包 novelgraph-worker）
├─ frontend/                Vue 3 + TS + Vite + Pinia + Naive UI
├─ deploy/                  docker-compose、Caddyfile、Dockerfile
└─ docs/dev/                开发文档（本文件、crypto.md、api-worker.md）
```

## 2. 后端约定

- 环境：`backend/.venv`（已装好依赖），命令一律 `cd backend && .venv/bin/python …`。
- 数据库：开发容器 `ng-dev`（`127.0.0.1:55432`，超级用户 `postgres/devsuper`，库 `novelgraph`）。**不要动别的容器**（`local-wp`、`redis-3000`）。
- 测试：`NG_TEST_DB=<你自己的库名> .venv/bin/python -m pytest tests/test_xxx.py -q`。conftest 会删建这个库并跑全部迁移，所以**每个开发者必须用不同的 NG_TEST_DB**（例如 `ngt_domain`、`ngt_ai`），否则互相覆盖。
- 所有 SQL 用 `app.db` 的 `rows/one/scalar/execute`（SQLAlchemy `text()`，命名参数 `:x`；jsonb 用 `CAST(:x AS jsonb)`，传 dict 会自动转 JSON）。不用 ORM。
- 每个请求一个事务：依赖 `deps.conn`（业务连接 novel_app，已 `set_config('app.user_id')`）。RLS 在库里，应用层仍要做角色判断（`deps.require_role(c, w, 'editor')`）以便给出清楚的 403。
- 写操作带 `If-Match`：依赖 `deps.version_header`；更新走 `crud.update(...)`（`WHERE version = :v`，冲突 409 附当前数据）。version/updated_at 由触发器维护，**不要手动 +1**。
- 自然主键表（appearance、event_role、entity_state、foreshadow_entity）写入用 `INSERT … ON CONFLICT (主键) DO UPDATE SET deleted_at = NULL, …`（M8）。
- 错误：抛 `errors.ApiError(status, code, message, details)`；数据库异常自动映射（42501→403，40001/55000/55006/23505/23P01→409，23503/23514/22023→422）。
- 审计：业务连接 `SELECT audit(:action, :target, CAST(:ip AS inet))`，动作名 `^[a-z][a-z_.]{2,40}$`，**不要用** `world.purge`、`user.anonymize`、`member.`、`key.`、`rotation.`、`setup.`、`admin.` 开头（数据库保留）。管理员接口用 `admin_audit()`（自动加 admin. 前缀）。
- 通知：`SELECT notify(:user, :world, :kind, :title, :link)`（只能发给同世界成员）。
- 正文（S 级）服务端**永远只见密文**：chapter.body_cipher/body_nonce、summary_cipher、event.summary_cipher、entity_state.note_cipher、ai_task.payload.cipher、ai_suggestion.target.cipher、ai_conversation.cipher。服务端不解密、不记录日志。
- 对象存储：一期用本地目录 `settings.object_store_dir`（key 形如 `worlds/<w>/maps/<id>.png`、`exports/<job>.zip`）；写一个 `app/storage.py` 小接口（put/get/delete/delete_prefix/url），以后换 S3。下载一律经 App 鉴权后流式返回（不给裸路径）。
- 时间切片（3.5）：书内关系 `book_id = B AND (chapters IS NULL OR chapters @> N)`；全局关系 `book_id IS NULL AND (years IS NULL OR Y IS NULL OR years @> Y)`。
- 区间在 JSON 里用 `[from, to)` 两元数组，`null` 表示开放；crud 自动转换 int4range。
- 列表：默认 50，最大 500；需要游标的接口用 `?after=<id>`。
- 限流：`deps.rate_limit(key, limit)`；`/ai/ask` 每分钟 10 次，导出每小时 10 次。

## 3. API 总表（全部前缀 /api/v1，世界内资源前缀 /worlds/{w}）

已实现：`routers/auth.py`（setup、login、totp、logout、session、me/password、me/sessions、me/keypair、me/recovery、me/devices、me/delete）、
`routers/worlds.py`（worlds CRUD、settings、members、invitations、invite accept、keys、rotation、purge）、`routers/admin.py`。

各模块负责实现的接口见各自任务说明；路径与 02 文档 5.3、16.10 一致。前端按 `/api/openapi.json` 生成类型（`frontend/src/api/schema.d.ts`）。

## 4. AI 建议（ai_suggestion）的 kind 与 target 格式（Worker 产出、服务端应用、前端展示三方共用）

| kind | target | 高风险（永远人工审核）|
|---|---|---|
| `new_entity` | `{type, name, aliases[], summary, attrs{}, tags[]}`（tags 自动加 "AI 新建"）| 否 |
| `set_attr` | `{entity_id, attrs{}}` | 否 |
| `set_state` | `{entity_id, chapter_id, attrs{}, before{}}`（境界、所在、身份、持有、存活…）| `存活=false`（死亡）、境界下降（按 world.settings.realm_order）、`状态` 含"损毁" |
| `new_relation` | `{src, dst, type, book_id, chapters:[from,null], years, attrs{}}` | 否 |
| `end_relation` | `{relation_id, end_chapter}` | **是** |
| `delete_relation` | `{relation_id}` | **是** |
| `new_event` | `{chapter_id, title, seq, location_id, roles:[{entity_id, role}]}` | 否 |
| `map_stop` | `{layer_id, traveler_id, place_id, chapter_no, book_id}`（往该人物的路线 polyline 加一站）| 否 |
| `destroy` | `{entity_id, chapter_id}`（物品损毁）| **是** |
| `merge` | `{keep_id, drop_id}` | **是** |
| `rename` | `{entity_id, name, aliases[]}` | **是** |
| `summary` | `{chapter_id, cipher, nonce, key_version}` → 写 chapter.summary_cipher | 否（只能人工或自动写，但不改设定）|
| `warning` | `{category: soft_conflict / ooc, subject_ids[], cipher, nonce, key_version}` | 只展示，不写库 |

`base_versions`：`{"entity:<id>": version, "relation:<id>": version}`；应用时版本不符 → 自动降级为待审核（自动模式）或 409（人工采纳）。
`evidence`：`{chapter_id, paras:[段落序号], offsets:[[start,end]]}`，**不含原文**。

自动保存模式（18.4）白名单：`set_state`（非高风险）、`new_relation`、`new_event`、`map_stop`、`new_entity`、`summary`；
设备所属用户必须是 editor/owner；置信度 ≥ `world.settings.sync.threshold`（默认 0.8）；每批写 `sync_batch`，事务内 `set_config('app.batch_id', <batch>, true)`，history 自动记 batch_id；可整批撤销（R27）。

## 5. 任务（ai_task.kind）

`ask`（优先级 1）、`search_body`（1）、`sync_chapter`（保存章节后同步，3）、`extract_entities`（9）、`extract_relations`（9）、`classify`（7）、`summarize`（8）、
`soft_conflict`（8）、`ooc_check`（8）、`dedup`（7）、`embed_entities`（6）、`embed_body`（6）、`export_full`（5）。
payload：S 级内容（问题文本等）放 `{cipher, nonce, key_version}`；其余明文字段如 `{chapter_id, paras:[...]}`。

## 6. 加密格式

见 `docs/dev/crypto.md`（浏览器与 Worker 必须逐字节一致）。

## 7. Worker 接口

见 `docs/dev/api-worker.md`。

## 8. 前端约定

- `frontend/`：Vue 3 + TypeScript + Vite + Pinia + Vue Router + Naive UI；图 AntV G6 5；编辑器 Tiptap 2（Markdown、Mention）；地图 Leaflet `CRS.Simple`；时间线 vis-timeline；argon2-browser；DOMPurify；不引第三方 CDN。
- 视觉、布局、交互照抄演示页（颜色变量、侧栏、顶栏、卡片、表单），深色主题用 CSS 变量。
- `src/api/client.ts`：fetch 包装，带 cookie、`X-CSRF-Token`、`If-Match`；409 弹出合并/刷新提示；401 跳登录。
- `src/crypto/`：密钥、包裹、正文加解密（crypto.md）；DEK 只以不可导出 CryptoKey 存在内存；锁定时清空。
- 路由：`/setup`、`/login`、`/unlock`、`/recover`、`/invite/:token`、`/w/:world/...`（home、entities、entities/:id、graph、timeline、map、outline、chapters/:id、foreshadows、rules、search、ai、ai-settings、io、settings/*、trash）、`/me/*`、`/admin/*`。

## 9. 协作规则

- **不要运行 git**（commit 由协调者统一做）。
- 只改自己任务说明里列出的文件/目录；公共文件（`app/config.py db.py errors.py security.py deps.py crud.py`）只能**追加**新函数，不改已有签名。需要改公共行为时在报告里写明。
- 交付标准：对应 pytest 全部通过（用自己的 NG_TEST_DB）；前端 `pnpm build` 与 `pnpm vue-tsc --noEmit` 通过。
- 报告：完成了哪些接口/页面、测试结果（命令 + 通过数）、没做完的和原因、对公共文件的改动。
