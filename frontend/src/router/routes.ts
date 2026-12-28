// 自动整理自 views/README.md 的页面清单；新增页面时在这里加一行即可。
import type { RouteRecordRaw } from 'vue-router'

/** /w/:world/ 下的子路由 */
export const worldRoutes: RouteRecordRaw[] = [
  { path: '', redirect: { name: 'world-home' } },
  { path: 'home', name: 'world-home', component: () => import('@/views/world/WorldHomeView.vue'), meta: { title: '世界首页' } },
  { path: 'entities', name: 'entities', component: () => import('@/views/world/EntitiesView.vue'), meta: { title: '设定库' } },
  { path: 'entities/:id', name: 'entity-detail', component: () => import('@/views/world/EntityDetailView.vue'), meta: { title: '设定详情' } },
  { path: 'graph', name: 'graph', component: () => import('@/views/world/GraphView.vue'), meta: { title: '关系图' } },
  { path: 'timeline', name: 'timeline', component: () => import('@/views/world/TimelineView.vue'), meta: { title: '时间线' } },
  { path: 'map', name: 'map', component: () => import('@/views/world/MapView.vue'), meta: { title: '地图' } },
  { path: 'outline', name: 'outline', component: () => import('@/views/world/OutlineView.vue'), meta: { title: '大纲' } },
  { path: 'chapters', name: 'chapters', component: () => import('@/views/world/ChaptersView.vue'), meta: { title: '章节列表' } },
  { path: 'chapters/:id', name: 'chapter-editor', component: () => import('@/views/world/ChapterEditorView.vue'), meta: { title: '章节编辑' } },
  { path: 'foreshadows', name: 'foreshadows', component: () => import('@/views/world/ForeshadowsView.vue'), meta: { title: '伏笔看板' } },
  { path: 'rules', name: 'rules', component: () => import('@/views/world/RulesView.vue'), meta: { title: '一致性检查' } },
  { path: 'search', name: 'search', component: () => import('@/views/world/SearchView.vue'), meta: { title: '检索' } },
  { path: 'ai', name: 'ai', component: () => import('@/views/world/AiView.vue'), meta: { title: 'AI 助手' } },
  { path: 'ai-settings', name: 'ai-settings', component: () => import('@/views/world/AiSettingsView.vue'), meta: { title: 'AI 设置' } },
  { path: 'io', name: 'io', component: () => import('@/views/world/IoView.vue'), meta: { title: '导入导出' } },
  { path: 'trash', name: 'trash', component: () => import('@/views/world/TrashView.vue'), meta: { title: '回收站' } },
  { path: 'codex', name: 'codex', component: () => import('@/views/world/CodexView.vue'), meta: { title: '设定本' } },
  { path: 'compare', name: 'compare', component: () => import('@/views/world/CompareView.vue'), meta: { title: '对比' } },
  { path: 'settings', redirect: { name: 'settings-basic' } },
  { path: 'settings/basic', name: 'settings-basic', component: () => import('@/views/settings/BasicSettingsView.vue'), meta: { title: '世界设置 · 基本信息' } },
  { path: 'settings/members', name: 'settings-members', component: () => import('@/views/settings/MembersSettingsView.vue'), meta: { title: '世界设置 · 成员与邀请' } },
  { path: 'settings/encryption', name: 'settings-encryption', component: () => import('@/views/settings/EncryptionSettingsView.vue'), meta: { title: '世界设置 · 加密' } },
  { path: 'settings/schemas', name: 'settings-schemas', component: () => import('@/views/settings/SchemasSettingsView.vue'), meta: { title: '世界设置 · 设定类型' } },
  { path: 'settings/relation-types', name: 'settings-relation-types', component: () => import('@/views/settings/RelationTypesSettingsView.vue'), meta: { title: '世界设置 · 关系类型' } },
  { path: 'settings/rules', name: 'settings-rules', component: () => import('@/views/settings/RulesSettingsView.vue'), meta: { title: '世界设置 · 一致性规则' } },
  { path: 'settings/sync', name: 'settings-sync', component: () => import('@/views/settings/SyncSettingsView.vue'), meta: { title: '世界设置 · AI 与同步' } },
  { path: 'settings/danger', name: 'settings-danger', component: () => import('@/views/settings/DangerSettingsView.vue'), meta: { title: '世界设置 · 危险操作' } },
]

/** /me/ 下的子路由 */
export const meRoutes: RouteRecordRaw[] = [
  { path: '', redirect: { name: 'me-profile' } },
  { path: 'profile', name: 'me-profile', component: () => import('@/views/me/ProfileView.vue'), meta: { title: '个人设置 · 资料' } },
  { path: 'prefs', name: 'me-prefs', component: () => import('@/views/me/PrefsView.vue'), meta: { title: '个人设置 · 偏好' } },
  { path: 'security', name: 'me-security', component: () => import('@/views/me/SecurityView.vue'), meta: { title: '个人设置 · 安全' } },
  { path: 'encryption', name: 'me-encryption', component: () => import('@/views/me/EncryptionView.vue'), meta: { title: '个人设置 · 加密' } },
  { path: 'notifications', name: 'me-notifications', component: () => import('@/views/me/NotificationsView.vue'), meta: { title: '个人设置 · 通知' } },
  { path: 'account', name: 'me-account', component: () => import('@/views/me/AccountView.vue'), meta: { title: '个人设置 · 账号' } },
]

/** /admin/ 下的子路由（仅管理员） */
export const adminRoutes: RouteRecordRaw[] = [
  { path: '', redirect: { name: 'admin-settings' } },
  { path: 'settings', name: 'admin-settings', component: () => import('@/views/admin/AdminSettingsView.vue'), meta: { title: '系统管理 · 系统设置' } },
  { path: 'users', name: 'admin-users', component: () => import('@/views/admin/AdminUsersView.vue'), meta: { title: '系统管理 · 用户管理' } },
  { path: 'audit', name: 'admin-audit', component: () => import('@/views/admin/AdminAuditView.vue'), meta: { title: '系统管理 · 审计日志' } },
  { path: 'backups', name: 'admin-backups', component: () => import('@/views/admin/AdminBackupsView.vue'), meta: { title: '系统管理 · 备份' } },
  { path: 'info', name: 'admin-info', component: () => import('@/views/admin/AdminInfoView.vue'), meta: { title: '系统管理 · 系统信息' } },
]
