# Worker 接口（App ⇄ 本地 Worker ⇄ ws-gateway）

依据 02 文档 7、18.1、18.2。Worker **不监听任何端口**，只发出站请求。

## 鉴权

HTTP 头 `Authorization: Bearer <设备令牌>`（`ngd_` 开头，`POST /me/devices` 生成，明文只显示一次）。
App 用 `deps.device` 校验令牌、`deps.device_conn` 以设备所属用户身份开业务事务（RLS 照常生效）。scope：`tasks`、`chapters:read`、`suggestions:write`。

## HTTP（App，前缀 /api/v1/worker）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/me` | `{user_id, username, device_id, config, worlds:[{id, name, role, key_version, rotation, encrypt_body}]}` |
| GET | `/keypair` | 设备所属用户最新的私钥密文（`private_cipher, private_nonce, kdf_salt, kdf_params, key_no, ecdh_pub, sign_pub`），Worker 本地用口令解开（只在 `login` 时用一次） |
| GET | `/worlds/{w}/keys` | 同 `GET /worlds/{w}/keys/me`（含包裹者签名公钥） |
| POST | `/tasks/claim` | body `{kinds?: [...]}`。执行 18.2 领取 SQL（只领设备所属用户可见世界；ask/search_body 只领本人创建的，K15；轮换中的世界不领）。返回 `{task: {id, world_id, kind, payload, attempt, priority} | null}` |
| POST | `/tasks/{id}/heartbeat` | `{attempt}` → 围栏条件续租 60 秒；失败 409（已被别人接手，Worker 立即放弃）|
| POST | `/tasks/{id}/yield` | `{attempt}` → 放回队列且不消耗重试次数（问答插队抢占）|
| POST | `/tasks/{id}/suggestions` | `{attempt, items:[{seq, kind, target, base_versions, evidence, confidence}]}`；围栏 INSERT（18.2）；kind/target 见 DEVPLAN 第 4 节 |
| POST | `/tasks/{id}/complete` | `{attempt, ok: bool, error?: str}`；完成时同任务旧 attempt 的 pending 建议标 stale；`sync_chapter` 任务在这里按世界同步模式自动写入（18.4）|
| GET | `/worlds/{w}/chapters/{id}` | 章节元数据 + 密文（`body_cipher, body_nonce, key_version, body_rev, book_id, no, title, outline`）；需要 `chapters:read` |
| GET | `/worlds/{w}/chapters?book=` | 章节列表（id, no, body_hash, body_rev, key_version）供 embed_body 增量 |
| GET | `/worlds/{w}/context?book=&max_chapter=` | 抽取用：实体名单（id, type, name, aliases，最多 300，优先本书出场）、关系类型、realm_order、本章前的人物状态 |
| POST | `/worlds/{w}/retrieve` | RAG 云端召回：`{terms:[分词], embedding:[1024], book_id, max_chapter, k:20}` → 实体片段（全文 top20 + 语义 top20，RRF 融合）+ 一跳邻居（按时间切片）|
| POST | `/worlds/{w}/embeddings` | `{items:[{entity_id, src_hash, embedding:[1024]}]}` 写 entity_embedding（upsert）|
| GET | `/worlds/{w}/export-pack?book=` | 设定类导出包（Markdown zip，不含正文），export_full 用 |

## WebSocket（ws-gateway：`wss://<host>/worker/ws`）

握手带同样的 Bearer 头。消息均为 JSON：

网关 → Worker：
- `{"type":"task_available","task_id":123,"kind":"ask","priority":1}`（LISTEN `ai_task_new` 后推送；Worker 收到就调 `/tasks/claim`）
- `{"type":"key_rotated","world_id":"..."}`（收到前不领该世界任务；收到后重新取密钥、清空本地向量库重建）
- `{"type":"revoked"}` 后断开（设备令牌被吊销，NOTIFY `device_revoked`）
- `{"type":"ping"}`

Worker → 网关：
- `{"type":"hello","version":"1.0.0","busy":false}`
- `{"type":"ask_chunk","task_id":123,"attempt":1,"seq":1,"cipher":"...","nonce":"..."}`（seq 从 1 开始，AAD 见 crypto.md）
- `{"type":"ask_done","task_id":123,"attempt":1,"sources":[{"kind":"entity","id":"..."},{"kind":"chapter","id":"...","no":12}]}`
- `{"type":"ask_error","task_id":123,"attempt":1,"error":"..."}`
- `{"type":"search_result","task_id":123,"attempt":1,"cipher":"...","nonce":"..."}`
- `{"type":"pong"}`

网关只转发、不落库；转发前校验 `(task_id, attempt)` 属于这个设备且租约有效。

## 浏览器 ⇄ 网关（SSE）

- `POST /api/v1/worlds/{w}/ai/ask`：`{task_id, cipher, nonce, key_version, scope, book_id, max_chapter}` → 插入 `ai_task(kind=ask)` + `NOTIFY ai_task_new`，响应 `text/event-stream`：
  - `event: queued`（data `{task_id}`）；提问者没有在线设备时额外 `event: no_device`（界面提示"你的本地 AI 设备未在线"，K15）
  - `event: chunk`（data `{seq, cipher, nonce}`）…
  - `event: done`（data `{sources}`）/ `event: error`
- `POST /api/v1/worlds/{w}/ai/search-body`：同上，结果 `event: result`（data `{cipher, nonce}`）。
- 取消：`POST /api/v1/worlds/{w}/ai/tasks/{id}/cancel`（App）。

## 网关内部

- 一条直连数据库的连接（`DATABASE_URL_DIRECT`，不经 PgBouncer）`LISTEN ai_task_new, device_revoked, key_rotated`；每 5 秒补扫 queued 任务防漏。
- 维护 `device_id → websocket`、`user_id → [device_id]`、`task_id → SSE 队列`。
- App 插入任务后 `SELECT pg_notify('ai_task_new', '<task_id>')`（载荷只放 id）。
