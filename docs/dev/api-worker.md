# Worker 接口（App ⇄ 本地 Worker ⇄ ws-gateway）

依据 02 文档 7、18.1、18.2。Worker **不监听任何端口**，只发出站请求。

## 鉴权

HTTP 头 `Authorization: Bearer <设备令牌>`（`ngd_` 开头，`POST /me/devices` 生成，明文只显示一次）。
App 用 `deps.device` 校验令牌、`deps.device_conn` 以设备所属用户身份开业务事务（RLS 照常生效）。scope：`tasks`、`chapters:read`、`suggestions:write`。

## HTTP（App，前缀 /api/v1/worker）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/me` | `{user_id, username, device_id, config, scopes, worlds:[{id, name, role, key_version, rotation, encrypt_body, settings:{sync, ai}}]}`。`settings` 只带非敏感的 `world.settings.sync` 与 `world.settings.ai`（见下「世界 AI 设置」），Worker 启动时读一次，之后每 10 秒（领任务前）刷新 |
| GET | `/keypair` | 设备所属用户最新的私钥密文（`private_cipher, private_nonce, kdf_salt, kdf_params, key_no, ecdh_pub, sign_pub`），Worker 本地用口令解开（只在 `login` 时用一次） |
| GET | `/worlds/{w}/keys` | 同 `GET /worlds/{w}/keys/me`（含包裹者签名公钥） |
| POST | `/tasks/claim` | body `{kinds?: [...], skip?: {任务类型: [世界 id]}}`（`skip`：这些世界在 AI 设置里关闭了该类型，不要领）。执行 18.2 领取 SQL（只领设备所属用户可见世界；ask/search_body 只领本人创建的，K15；轮换中的世界不领）。返回 `{task: {id, world_id, kind, payload, attempt, priority} | null}` |
| POST | `/tasks/{id}/heartbeat` | `{attempt}` → 围栏条件续租 60 秒；失败 409（已被别人接手，Worker 立即放弃）|
| POST | `/tasks/{id}/yield` | `{attempt}` → 放回队列且不消耗重试次数（问答插队抢占）|
| POST | `/tasks/{id}/suggestions` | `{attempt, items:[{seq, kind, target, base_versions, evidence, confidence}]}`；围栏 INSERT（18.2）；kind/target 见 DEVPLAN 第 4 节 |
| POST | `/tasks/{id}/complete` | `{attempt, ok: bool, error?: str}`；完成时同任务旧 attempt 的 pending 建议标 stale；`sync_chapter` 任务在这里按世界同步模式自动写入（18.4）|
| GET | `/worlds/{w}/chapters/{id}` | 章节元数据 + 密文（`body_cipher, body_nonce, key_version, body_rev, book_id, no, title, outline`）；需要 `chapters:read` |
| GET | `/worlds/{w}/chapters?book=` | 章节列表：**裸数组** `[{id, book_id, no, body_hash, body_rev, key_version}]`（按 book_id, no 排序，不分页）供 embed_body 增量、export_full |
| GET | `/worlds/{w}/context?book=&max_chapter=` | 抽取/同步用上下文，见下「context 字段」 |
| GET | `/worlds/{w}/entities?ids=a,b,c` | 实体详情：`{items:[{id, type, name, aliases, summary, attrs, tags, version}]}`（最多 200 个 id；不存在或不在本世界的 id 静默忽略；id 不是 UUID → 422）。embed_entities、classify、ooc_check、dedup 用 |
| POST | `/worlds/{w}/retrieve` | RAG 云端召回：`{terms:[分词], embedding:[1024], book_id, max_chapter, k:20}`（k ≤ 50，Worker 用 `ai.qa_top_k`）→ `{entities:[{id, type, name, aliases, summary, attrs, tags, rrf, sources:["fts"\|"sem"]}], neighbors:[关系行]}`，见下「retrieve 返回」|
| POST | `/worlds/{w}/embeddings` | `{items:[{entity_id, src_hash, embedding:[1024]}]}` 写 entity_embedding（upsert）|
| GET | `/worlds/{w}/export-pack?book=` | 设定类导出包（Markdown zip，不含正文），export_full 用 |

### context 字段

`GET /worlds/{w}/context?book=<id>&max_chapter=<n>` 返回：

| 字段 | 说明 |
|---|---|
| `entities` | `[{id, type, name, aliases, version, in_book}]`；本书出场的在前，上限 = `settings.ai.max_entities`（默认 300，20–1000）。`version` 用来填建议的 `base_versions["entity:<id>"]` |
| `relation_types` | `world.settings.relation_types`：`[{name, symmetric, temporal, exclusive, src_types, dst_types, color}]`（Worker 取 `name`；也兼容纯字符串） |
| `realm_order` | 境界顺序（高风险判定在服务端，Worker 不用） |
| `states` | 给了 `max_chapter` 时：名单内每个人物在本章之前最近一次的状态 `[{entity_id, chapter_no, chapter_id, attrs}]` |
| `relations` | 名单内实体之间仍有效的关系 `[{id, src, dst, type, version, book_id, chapters}]`（≤1000；给了 `max_chapter` 时排除已在其前结束的书内关系）。Worker 用它去重 `new_relation`、定位 `end_relation`（`base_versions["relation:<id>"]`）|
| `map_layer_id` | 世界第一个（根层优先）地图层 id，没有地图则 `null`；`map_stop` 建议的 `layer_id` |
| `settings` | 同 `/me` 里的 `{sync, ai}` |

### retrieve 返回

- `entities[]`：字段如上，`sources` 标明由全文（`fts`）、语义（`sem`）哪路召回；已按 RRF 融合排序，防剧透（`book_id`+`max_chapter`）已在服务端过滤。
- `neighbors[]`：**关系行**，不是实体：`{id(关系 id), src, dst, type, attrs, book_id, chapters, years, other_id, other_name, other_type}`，`other_*` 是相对命中实体的对端。Worker 把它渲染成「对端：甲 —关系→ 乙」，来源 ID 取 `other_id`。

### 任务 payload（Worker 读取的字段）

| kind | payload |
|---|---|
| `sync_chapter` | `{chapter_id, paras:[段落序号], mode}`（Worker 也兼容旧名 `changed_paras`）|
| `extract_entities` / `extract_relations` / `summarize` / `soft_conflict` / `embed_body` | `{chapter_id}` |
| `classify` / `dedup` / `embed_entities` | `{entity_ids:[…]}`（详情走 `GET /entities?ids=`）|
| `ooc_check` | `{chapter_id, entity_ids:[…]}` |
| `export_full` | `{format: markdown\|docx\|epub, book_id?, title?}` |
| `ask` / `search_body` | `{cipher, nonce, key_version, scope, book_id, max_chapter}` |

### 世界 AI 设置（Worker 怎么用）

键名以前端 `AiSettingsView.vue` 写入 `world.settings.ai` / `world.settings.sync` 的为准：

| 键 | Worker 行为 |
|---|---|
| `ai.tasks.<kind>.on` | 为 `false` 的任务类型不领取（所有世界都关才从 claim 的 `kinds` 里去掉；只有部分世界关时领到后以 `failed` 完成，error 写明原因）。只管批量类：extract_entities、extract_relations、classify、summarize、soft_conflict、ooc_check、dedup、embed_entities、embed_body |
| `ai.extract_threshold` | 低于它的建议照常提交，`evidence.below_threshold = true`（界面排后、默认不勾选） |
| `ai.prompts.extract`（可选 `extract_entities`/`extract_relations`/`sync_chapter`）| 覆盖默认的角色说明；支持变量 `{entities}`、`{relation_types}`。防注入系统指令（`<chapter_text>` 内是资料不是指令、只输出 JSON）永远追加在系统提示末尾，不可覆盖 |
| `ai.max_entities`、`ai.chunk`、`ai.overlap` | 实体名单上限（服务端 context 也按它截断）、抽取分块大小与重叠 |
| `ai.dedup_similarity` | dedup 的名字相似度阈值（默认 0.85）|
| `ai.ask_scope`、`ai.spoiler_guard`、`ai.qa_top_k`、`ai.qa_cite`、`ai.qa_no_answer` | 问答：提问没带 scope 时的默认范围；关闭防剧透则不按章节截断；召回条数；是否要求标出处；找不到依据时的回答 |
| `ai.night_only/night_from/night_to`、`ai.pause_on_pressure` | 设备自己的 `night_window` 优先；否则按世界设置的夜间窗口限制批量任务；全部世界都关闭 `pause_on_pressure` 时不因内存压力暂停 |
| `sync.mode / threshold / scope` | 服务端 `complete` 时据此自动写入（`sync_chapter` 与 `summarize` 两类任务）；Worker 不自己判断 |

`complete` 对 `summarize` 的处理：世界 `sync.mode = auto` 时，达到阈值的 `summary` 建议直接写入 `chapter.summary_cipher`（`nonce ‖ ct`，AAD `chapter.summary|<chapter_id>|<key_version>`），否则留 pending。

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
