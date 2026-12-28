# 页面占位说明

每个页面一个文件，目前都是 `PlaceholderPage`（标题 + "开发中"）。同事按页面填充时：直接替换对应 `.vue` 的内容，路由已在 `src/router/routes.ts` 注册，不需要改路由。

约定：
- 当前世界、当前书、角色、DEK 都从 `useWorldStore()` / `useKeyringStore()` 取；页面挂载时世界已经 `enter()` 完成（见 `components/AppShell.vue`）。
- 请求一律走 `src/api/client.ts` 的 `api.get/post/put/del`；写操作传 `{ version }` 变成 `If-Match`；409 会自动弹"数据已被修改"对话框，调用方捕获 `ConflictError`（含 `current` 和用户的选择 `choice`）。
- 通用组件在 `src/components/`：`FormFieldGenerator`、`EntityPicker`、`RangeInput`、`ConfirmDialog`、`EmptyState`、`LoadingSkeleton`。
- 正文与摘要加解密：`src/crypto/dek.ts`（`sealChapterBody`、`openChapterBody`、`sealSummary`、`bodyHash`、`paragraphHashes`），AAD 见 `src/crypto/aad.ts`；DEK 用 `useKeyringStore().getDek(worldId, keyVersion)` 取。
- 演示页路径均相对 `/Users/bjsttlp176/WorkSpace/ClaudeProject/novelgraph/demo/`。
- 每个页面里的 `loading / empty / error` 状态用 `LoadingSkeleton` 与 `EmptyState`。

## 世界内页面（/w/:world/…）

| 路由 | 文件 | 对应演示页 | 需要的接口 |
|---|---|---|---|
| `/w/:world/home` | `src/views/world/WorldHomeView.vue` | index.html #p-home；app1.js stats/recent/todo 渲染；app9.js notices() | GET /worlds/{w}（统计）、GET /worlds/{w}/snapshot、GET /worlds/{w}/timeline、GET /notifications |
| `/w/:world/entities` | `src/views/world/EntitiesView.vue` | app1.js renderEntList()；app5.js entityForm()/newEntity | GET/POST /worlds/{w}/entities、GET /worlds/{w}/entities/counts、GET /worlds/{w}/schemas |
| `/w/:world/entities/:id` | `src/views/world/EntityDetailView.vue` | app1.js showEnt()/stateAt()/evolution()/eventsOf()；app5.js newRelation/newEvent/newState/trashEntity | GET/PUT/DELETE /worlds/{w}/entities/{id}、/entities/{id}/raw、关系/事件/状态接口（领域模块） |
| `/w/:world/graph` | `src/views/world/GraphView.vue` | app1.js drawGraph()/bindDrag()/showNode()；app5.js newRelation() | GET /worlds/{w}/graph/neighbors、/graph/overview、/graph/path、/graph/centrality、GET /worlds/{w}/relation-types |
| `/w/:world/timeline` | `src/views/world/TimelineView.vue` | index.html #p-timeline；app2.js 时间线渲染 | GET /worlds/{w}/timeline |
| `/w/:world/map` | `src/views/world/MapView.vue` | app2.js drawMap()；app7.js zoomMap/showPlace/addPlace/finishRegion/editRegion/addRouteStop | 地图图层、地点、区域、路线接口（领域模块） |
| `/w/:world/outline` | `src/views/world/OutlineView.vue` | app8.js drawOutline()/editTotal/editVolume/editArc/editChapterOutline/written() | 大纲、卷、分段接口（领域模块） |
| `/w/:world/chapters` | `src/views/world/ChaptersView.vue` | app5.js newChapter()；app3.js loadCh() 的章节下拉 | GET/POST /worlds/{w}/chapters?book=（领域模块） |
| `/w/:world/chapters/:id` | `src/views/world/ChapterEditorView.vue` | app3.js loadCh()/mentionHTML()/updateAppear()；app5.js renderEdPanel()/editChOutline()；app10.js 草稿自动保存；app9.js drawSyncPanel() | GET/PUT /worlds/{w}/chapters/{id}（密文，If-Match）、修订、出场；使用 src/crypto 的 sealChapterBody/openChapterBody/bodyHash |
| `/w/:world/foreshadows` | `src/views/world/ForeshadowsView.vue` | app3.js drawKanban()/showFs()；app5.js newForeshadow() | 伏笔接口（领域模块） |
| `/w/:world/rules` | `src/views/world/RulesView.vue` | app3.js drawRules() | 规则与违规接口（领域模块） |
| `/w/:world/search` | `src/views/world/SearchView.vue` | app1.js 搜索框 #q 与 #p-search；密文正文检索走 /ai/search-body（网关 SSE） | GET /worlds/{w}/search、POST /worlds/{w}/ai/search-body |
| `/w/:world/ai` | `src/views/world/AiView.vue` | app4.js say()/drawSugs()；app9.js reviewModal()/applyChange() | POST /worlds/{w}/ai/tasks/reserve、POST /worlds/{w}/ai/ask（SSE）、建议队列接口；api/sse.ts 的 postSse |
| `/w/:world/ai-settings` | `src/views/world/AiSettingsView.vue` | app6.js drawAiSet() | GET/PUT /worlds/{w}/settings（ai、sync）、GET/POST /me/devices、任务队列 |
| `/w/:world/io` | `src/views/world/IoView.vue` | index.html #p-io | GET/POST /jobs、/worlds/{w}/export-pack |
| `/w/:world/trash` | `src/views/world/TrashView.vue` | app11.js drawTrash() | GET /worlds/{w}/trash、POST /worlds/{w}/trash/{id}/restore |
| `/w/:world/codex` | `src/views/world/CodexView.vue` | 02 文档 6.1：按类型生成表格并导出 Excel | GET /worlds/{w}/entities?type= |
| `/w/:world/compare` | `src/views/world/CompareView.vue` | GET /worlds/{w}/compare；同一实体两本书或两章时状态并排 | GET /worlds/{w}/compare |

## 世界设置（/w/:world/settings/…）

| 路由 | 文件 | 对应演示页 | 需要的接口 |
|---|---|---|---|
| `/w/:world/settings/basic` | `src/views/settings/BasicSettingsView.vue` | app11.js drawWset()（基本信息页签） | GET/PUT /worlds/{w}、PUT /worlds/{w}/settings |
| `/w/:world/settings/members` | `src/views/settings/MembersSettingsView.vue` | app11.js drawWset()/newInvite()/ownerCheck()/safetyCheck() | GET /worlds/{w}/members、POST/GET/DELETE /worlds/{w}/invitations、POST /worlds/{w}/keys（授权正文：crypto.wrapDekFor）、PUT/DELETE /worlds/{w}/members/{uid} |
| `/w/:world/settings/encryption` | `src/views/settings/EncryptionSettingsView.vue` | app11.js rotateKey()/safetyCheck()/ownerCheck() | POST /worlds/{w}/rotation/begin|finish|cancel、GET /rotation/todo、PUT /rotation/revisions|events|states |
| `/w/:world/settings/schemas` | `src/views/settings/SchemasSettingsView.vue` | app11.js addField()/newType()/yamlModal()；app5.js SCHEMA | GET/PUT /worlds/{w}/schemas、/schemas/yaml |
| `/w/:world/settings/relation-types` | `src/views/settings/RelationTypesSettingsView.vue` | app11.js drawWset() | GET/PUT /worlds/{w}/relation-types |
| `/w/:world/settings/rules` | `src/views/settings/RulesSettingsView.vue` | app3.js drawRules() 的规则列表 | 规则接口（领域模块） |
| `/w/:world/settings/sync` | `src/views/settings/SyncSettingsView.vue` | app6.js 章节同步页签 | PUT /worlds/{w}/settings（sync、ai） |
| `/w/:world/settings/danger` | `src/views/settings/DangerSettingsView.vue` | app11.js drawWset() 危险操作 | POST /worlds/{w}/archive、POST /worlds/{w}/purge、POST /worlds/{w}/purge/{jid}/cancel |

## 个人设置（/me/…）

| 路由 | 文件 | 对应演示页 | 需要的接口 |
|---|---|---|---|
| `/me/profile` | `src/views/me/ProfileView.vue` | app11.js drawMe() | GET/PUT /me/settings |
| `/me/prefs` | `src/views/me/PrefsView.vue` | app11.js drawMe()/savePref()（主题、字号、行宽、自动保存间隔） | GET/PUT /me/settings；主题已在 stores/ui.ts |
| `/me/security` | `src/views/me/SecurityView.vue` | app11.js changePw()/totpOn()/totpOff()/backupCodes() | PUT /me/password、POST /auth/totp/setup|enable|disable、POST /auth/backup-codes、GET/DELETE /me/sessions、GET/POST/PUT/DELETE /me/devices |
| `/me/encryption` | `src/views/me/EncryptionView.vue` | app11.js changeEnc()/newRecovery() | PUT /me/keypair（crypto.unlockWithPassphrase + 重新包裹）、GET/POST /me/recovery、POST /me/keypair/rotate |
| `/me/notifications` | `src/views/me/NotificationsView.vue` | app11.js drawMe() | GET /notifications、POST /notifications/read |
| `/me/account` | `src/views/me/AccountView.vue` | app11.js drawMe() | POST /me/delete |

## 系统管理（/admin/…，仅管理员）

| 路由 | 文件 | 对应演示页 | 需要的接口 |
|---|---|---|---|
| `/admin/settings` | `src/views/admin/AdminSettingsView.vue` | app11.js drawAdmin() | GET/PUT /admin/settings |
| `/admin/users` | `src/views/admin/AdminUsersView.vue` | app11.js drawAdmin()/tempPw() | GET/POST /admin/users、PUT /admin/users/{id}、POST /admin/users/{id}/reset-password |
| `/admin/audit` | `src/views/admin/AdminAuditView.vue` | app11.js drawAudit() | GET /admin/audit |
| `/admin/backups` | `src/views/admin/AdminBackupsView.vue` | app11.js restoreBk() | GET/POST /admin/backups、POST /admin/backups/{id}/restore |
| `/admin/info` | `src/views/admin/AdminInfoView.vue` | app11.js drawAdmin() | GET /admin/info |

## 已完成（不是占位）

`/setup`、`/passphrase`、`/login`、`/unlock`、`/recover`、`/forgot`、`/invite/:token`，以及 AppShell（顶栏、侧栏、世界/书切换与新建、帮助、引导、通知）。
