<script setup lang="ts">
import { computed, h, nextTick, onMounted, ref, watch } from 'vue'
import { useViewport } from '@/composables/useViewport'
import { busy, isNavigating } from '@/composables/useBusy'
import { NDropdown, NTooltip } from 'naive-ui'
import USelect from './ui/USelect.vue'
import UIcon from './ui/UIcon.vue'
import { RouterLink, RouterView, useRoute, useRouter } from 'vue-router'
import { useSessionStore } from '@/stores/session'
import { useWorldStore } from '@/stores/world'
import { useKeyringStore } from '@/stores/keyring'
import { useUiStore } from '@/stores/ui'
import { useCan } from '@/composables/useCan'
import { useShortcuts } from '@/composables/useShortcuts'
import { loadAndApplyPrefs } from '@/composables/useUserPrefs'
import NotificationBell from './NotificationBell.vue'
import HelpDrawer from './HelpDrawer.vue'
import GuideTour from './GuideTour.vue'
import OwnerCheckDialog from './OwnerCheckDialog.vue'
import NewWorldModal from './NewWorldModal.vue'
import NewBookModal from './NewBookModal.vue'
import LoadingSkeleton from './LoadingSkeleton.vue'

const route = useRoute()
const router = useRouter()
const session = useSessionStore()
const world = useWorldStore()
const ring = useKeyringStore()
const ui = useUiStore()
const can = useCan()
useShortcuts()
void loadAndApplyPrefs() // 登录后/刷新后应用个人偏好（字号、行宽、主题）

const worldId = computed(() => route.params.world as string | undefined)
const showNewWorld = ref(false)
const showNewBook = ref(false)
const newMenu = ref(false)
const search = ref('')
const searchEl = ref<HTMLInputElement>()
const loading = ref(!!route.params.world) // 世界页刷新时先等 enterWorld 取到世界，各页才能放心读 world.current
const loadError = ref('')

const NAV: { name: string; icon: string; label: string }[] = [
  { name: 'world-home', icon: 'home', label: '世界首页' },
  { name: 'entities', icon: 'cards', label: '设定库' },
  { name: 'graph', icon: 'graph', label: '关系图' },
  { name: 'timeline', icon: 'timeline', label: '时间线' },
  { name: 'map', icon: 'map', label: '地图' },
  { name: 'outline', icon: 'outline', label: '大纲' },
  { name: 'chapters', icon: 'chapters', label: '章节' },
  { name: 'foreshadows', icon: 'foreshadow', label: '伏笔看板' },
  { name: 'rules', icon: 'rules', label: '一致性检查' },
  { name: 'codex', icon: 'codex', label: '设定本' },
  { name: 'compare', icon: 'compare', label: '对比' },
  { name: 'search', icon: 'search', label: '检索' },
  { name: 'ai', icon: 'ai', label: 'AI 助手' },
  { name: 'ai-settings', icon: 'settings', label: 'AI 设置' },
  { name: 'io', icon: 'io', label: '导入导出' },
  { name: 'trash', icon: 'trash', label: '回收站' },
  { name: 'settings-basic', icon: 'world', label: '世界设置' },
]
const ADMIN_NAV = [{ name: 'admin-settings', icon: 'shield', label: '系统管理' }]

// ---- 加载反馈：顶部进度条（超过 150ms 才出现）+ 点过的菜单项立即高亮并转圈 ----
const showBar = ref(false)
let barTimer: ReturnType<typeof setTimeout> | undefined
watch(busy, (b) => {
  clearTimeout(barTimer)
  if (b) barTimer = setTimeout(() => (showBar.value = true), 150)
  else showBar.value = false
})
const pendingNav = ref<string | null>(null)
watch([() => route.fullPath, isNavigating], ([, nav]) => { if (!nav) pendingNav.value = null })
watch(() => world.current?.id, () => (pendingNav.value = null))
function markNav(name: string) { if (route.name !== name) pendingNav.value = name }

// ---- 移动端：侧栏抽屉、底部标签栏、搜索行 ----
const vp = useViewport()
const navOpen = ref(false)
const searchOpen = ref(false)
watch(() => route.fullPath, () => { navOpen.value = false; searchOpen.value = false })
watch(vp.isPc, (pc) => pc && (navOpen.value = false))
watch(navOpen, (o) => document.documentElement.classList.toggle('nav-open', o))
const TABS = [
  { name: 'world-home', icon: 'home', label: '首页' },
  { name: 'entities', icon: 'cards', label: '设定' },
  { name: 'graph', icon: 'graph', label: '关系图' },
  { name: 'chapters', icon: 'chapters', label: '章节' },
]
const pageTitle = computed(() => {
  const n = String(route.name ?? '')
  const hit = NAV.find((x) => x.name === n) ?? (n.startsWith('settings-') ? NAV.find((x) => x.name === 'settings-basic') : undefined)
  if (hit) return hit.label
  if (n === 'entity-detail') return '设定详情'
  if (n === 'chapter-editor') return '写作'
  if (route.path.startsWith('/me')) return '个人设置'
  if (route.path.startsWith('/admin')) return '系统管理'
  return world.current?.name ?? 'NovelGraph'
})
const tabOn = (name: string) => route.name === name || (name === 'entities' && route.name === 'entity-detail') || (name === 'chapters' && String(route.name).startsWith('chapter'))
async function openSearch() {
  searchOpen.value = !searchOpen.value
  if (searchOpen.value) { await nextTick(); searchEl.value?.focus() }
}
const isAdminRoute = computed(() => route.path.startsWith('/admin'))
const inWorld = computed(() => !!worldId.value)

async function enterWorld(id: string) {
  loading.value = true
  loadError.value = ''
  try {
    await world.enter(id)
    if (world.isOwner && !ui.isGuided(id) && world.books.length === 0) ui.guideStep = 0
  } catch (e) {
    loadError.value = (e as Error).message
  } finally {
    loading.value = false
  }
}

onMounted(async () => {
  await world.loadWorlds().catch(() => undefined)
  if (worldId.value) await enterWorld(worldId.value)
  else if (!isAdminRoute.value && route.path.startsWith('/me') === false) await goDefault()
})
watch(worldId, (id) => id && id !== world.current?.id && enterWorld(id))
// 解锁状态变化后重新取世界密钥
watch(() => ring.unlocked, () => world.current && world.loadKeys())
watch(() => ui.searchFocusTick, () => searchEl.value?.focus())
watch(() => ui.newMenuTick, () => (newMenu.value = true))

async function goDefault() {
  const last = localStorage.getItem('ng_last_world')
  const target = world.worlds.find((w) => w.id === last) ?? world.worlds[0]
  if (target) await router.replace({ name: 'world-home', params: { world: target.id } })
}

const worldOptions = computed(() => [
  ...world.worlds.map((w) => ({ label: w.name, value: w.id })),
  { label: '＋ 新建世界…', value: '__new', action: true },
])
const bookOptions = computed(() => [
  ...world.books.map((b) => ({ label: b.name, value: b.id })),
  ...(can.write.value ? [{ label: '＋ 新建书…', value: '__new', action: true }] : []),
])
function onWorldChange(v: string) {
  if (v) void router.push({ name: 'world-home', params: { world: v } })
}
function doSearch() {
  if (worldId.value && search.value.trim()) void router.push({ name: 'search', params: { world: worldId.value }, query: { q: search.value.trim() } })
}
function go(name: string) {
  newMenu.value = false
  if (worldId.value) void router.push({ name, params: { world: worldId.value } })
}
function toPath(p: string) {
  void router.push(p)
}
// 没设过加密口令（没有密钥对）：没有东西可解锁，点标签去设置口令
const noKey = computed(() => !session.hasKeypair)
async function toggleLock() {
  if (noKey.value) {
    await router.push({ name: 'me-encryption' })
    return
  }
  if (ring.unlocked) {
    ring.lock()
    ring.skipped = false
    await router.push({ name: 'unlock', query: { redirect: route.fullPath } })
  } else await router.push({ name: 'unlock', query: { redirect: route.fullPath } })
}
async function logout() {
  await session.logout()
  await router.replace({ name: 'login' })
}

const ico = (n: string) => () => h(UIcon, { name: n, size: 16 })
const newOptions = computed(() => [
  ...(can.write.value
    ? [
        { label: '书', key: 'book', icon: ico('book') },
        { label: '章节', key: 'chapters', icon: ico('chapters') },
        { label: '设定', key: 'entity', icon: ico('cards') },
      ]
    : []),
  { label: '世界', key: 'world', icon: ico('world') },
])
function onNew(k: string) {
  if (k === 'book') showNewBook.value = true
  else if (k === 'world') showNewWorld.value = true
  else if (k === 'chapters') go('chapters')
  else void router.push({ name: 'entities', params: { world: worldId.value }, query: { new: String(Date.now()) } })
}
const userOptions = computed(() => [
  ...(vp.isPhone.value ? [{ key: 'uname', label: session.user?.username ?? '', disabled: true, icon: ico('user') }, { type: 'divider', key: 'd0' }] : []),
  { key: 'me', label: '个人设置', icon: ico('user') },
  ...(inWorld.value ? [{ key: 'ws', label: '世界设置', icon: ico('settings') }] : []),
  ...(session.user?.is_admin ? [{ key: 'admin', label: '系统管理', icon: ico('shield') }] : []),
  ...(inWorld.value ? [{ key: 'trash', label: '回收站', icon: ico('trash') }] : []),
  { type: 'divider', key: 'd1' },
  noKey.value
    ? { key: 'lock', label: '启用加密', icon: ico('lock') }
    : { key: 'lock', label: ring.unlocked ? '锁定正文' : '解锁正文', icon: ico(ring.unlocked ? 'lock' : 'unlock') },
  { key: 'theme', label: ui.dark ? '浅色主题' : '深色主题', icon: ico(ui.dark ? 'sun' : 'moon') },
  ...(vp.isPhone.value ? [{ key: 'help', label: '帮助', icon: ico('help') }] : []),
  { type: 'divider', key: 'd2' },
  { key: 'logout', label: '退出登录', icon: ico('logout') },
])
function onUser(k: string) {
  if (k === 'me') toPath('/me')
  else if (k === 'ws') go('settings-basic')
  else if (k === 'admin') toPath('/admin')
  else if (k === 'trash') go('trash')
  else if (k === 'lock') void toggleLock()
  else if (k === 'theme') ui.theme = ui.dark ? 'light' : 'dark'
  else if (k === 'help') ui.helpOpen = true
  else if (k === 'logout') void logout()
}
const initial = computed(() => (session.user?.username ?? '?').slice(0, 1).toUpperCase())

const keyBanner = computed(() => {
  if (!world.current) return null
  if (world.current.rotation_required) return { cls: 'err', text: '⚠ 需要先完成密钥轮换（有成员被移除）。完成前不能写正文。' }
  if (world.current.rotation) return { cls: '', text: '密钥轮换进行中：只有所有者能写正文。' }
  switch (world.keyState) {
    case 'waiting_owner':
      return { cls: '', text: '等待所有者授权正文：现在可以看设定，正文显示为密文。' }
    case 'locked':
      return { cls: '', text: '正文未解锁：请输入加密口令。' }
    case 'error':
      return { cls: 'err', text: '世界密钥处理失败：' + world.keyError }
    default:
      return null
  }
})
const lockText = computed(() => (noKey.value ? '未启用加密' : ring.unlocked ? '正文已解锁' : '正文未解锁'))
const lockTitle = computed(() => (noKey.value ? '还没有设置加密口令，点击去设置' : lockText.value + '（点击锁定或解锁正文）'))
const lockIcon = computed(() => (noKey.value || !ring.unlocked ? 'lock' : 'unlock'))
</script>

<template>
  <div class="app" :class="{ 'has-tabs': inWorld && vp.isPhone.value }">
    <div class="top-progress" :class="{ on: showBar }" role="progressbar" aria-label="加载中" :aria-hidden="!showBar" />
    <div v-if="navOpen" class="side-mask" @click="navOpen = false" />
    <aside class="side" :class="{ open: navOpen }" :aria-hidden="vp.isPhone.value && !navOpen ? 'true' : undefined">
      <div class="logo">
        <span class="logo-t">NovelGraph<small>小说设定图谱</small></span>
        <button v-if="!vp.isPc.value" class="ibtn side-x" aria-label="关闭导航" @click="navOpen = false"><UIcon name="close" :size="18" /></button>
      </div>
      <div v-if="vp.isPhone.value" class="side-pick">
        <USelect aria-label="切换世界" :options="worldOptions" :model-value="worldId ?? null" placeholder="选择世界…" @update:model-value="onWorldChange" @action="showNewWorld = true" />
        <USelect v-if="inWorld" aria-label="切换书" :options="bookOptions" :model-value="world.bookId ?? null" :placeholder="world.books.length ? '选择书' : '（还没有书）'" @update:model-value="(v: string) => v && world.selectBook(v)" @action="showNewBook = true" />
        <span class="lock" :class="{ off: !ring.unlocked && !noKey, nokey: noKey }" :title="lockTitle" role="button" tabindex="0" @click="toggleLock" @keydown.enter="toggleLock"><UIcon :name="lockIcon" :size="13" />{{ lockText }}</span>
      </div>
      <nav class="nav" :class="{ 'has-pending': !!pendingNav }" aria-label="主导航">
        <template v-if="inWorld">
          <RouterLink v-for="n in NAV" :key="n.name" :to="{ name: n.name, params: { world: worldId } }" :class="{ on: pendingNav ? pendingNav === n.name : route.name === n.name || (n.name === 'settings-basic' && String(route.name).startsWith('settings-')), pending: pendingNav === n.name }" @click="markNav(n.name)">
            <UIcon :name="n.icon" :size="17" /> <span class="t">{{ n.label }}</span><span v-if="pendingNav === n.name" class="nav-spin" aria-hidden="true" /><span class="tip">{{ n.label }}</span>
          </RouterLink>
        </template>
        <template v-if="session.user?.is_admin">
          <div class="sep">管理</div>
          <RouterLink v-for="n in ADMIN_NAV" :key="n.name" :to="{ name: n.name }"><UIcon :name="n.icon" :size="17" /> <span class="t">{{ n.label }}</span><span class="tip">{{ n.label }}</span></RouterLink>
        </template>
      </nav>
      <div class="foot">{{ session.user?.username }}<br />{{ world.current ? (world.role === 'owner' ? '所有者' : world.role === 'editor' ? '编辑' : '只读') : '' }}</div>
    </aside>

    <section class="main">
      <header class="top">
        <button v-if="!vp.isPc.value" class="ibtn menu-btn" aria-label="打开导航" @click="navOpen = true"><UIcon name="menu" :size="20" /></button>
        <template v-if="!vp.isPhone.value">
          <USelect :width="vp.isTablet.value ? 140 : 168" aria-label="切换世界" :options="worldOptions" :model-value="worldId ?? null" placeholder="选择世界…" @update:model-value="onWorldChange" @action="showNewWorld = true" />
          <USelect v-if="inWorld" :width="vp.isTablet.value ? 130 : 156" aria-label="切换书" :options="bookOptions" :model-value="world.bookId ?? null" :placeholder="world.books.length ? '选择书' : '（还没有书）'" @update:model-value="(v: string) => v && world.selectBook(v)" @action="showNewBook = true" />
        </template>
        <div v-else class="page-title">{{ pageTitle }}</div>
        <input v-if="!vp.isPhone.value" ref="searchEl" v-model="search" class="input search" :placeholder="vp.isTablet.value ? '搜索……（回车）' : '搜索设定、章节、意思相近的内容……（⌘K，回车）'" @keydown.enter="doSearch" />
        <div class="right">
          <button v-if="vp.isPhone.value && inWorld" class="ibtn" aria-label="搜索" @click="openSearch"><UIcon name="search" :size="19" /></button>
          <NDropdown v-if="inWorld" trigger="click" :options="newOptions" placement="bottom-end" @select="onNew">
            <button v-if="vp.isPhone.value" class="ibtn new-ibtn" aria-label="新建"><UIcon name="plus" :size="20" /></button>
            <button v-else class="btn pri new-btn"><UIcon name="plus" :size="16" /> 新建</button>
          </NDropdown>
          <span v-if="!vp.isPhone.value" class="lock" :class="{ off: !ring.unlocked && !noKey, nokey: noKey, ico: vp.isTablet.value }" :title="lockTitle" role="button" tabindex="0" @click="toggleLock" @keydown.enter="toggleLock"><UIcon :name="lockIcon" :size="13" /><span v-if="!vp.isTablet.value">{{ lockText }}</span></span>
          <NotificationBell />
          <NTooltip v-if="!vp.isPhone.value" placement="bottom">
            <template #trigger>
              <button class="ibtn" aria-label="帮助" @click="ui.helpOpen = true"><UIcon name="help" :size="18" /></button>
            </template>
            帮助与快捷键（?）
          </NTooltip>
          <NDropdown trigger="click" :options="userOptions" placement="bottom-end" @select="onUser">
            <button class="userbtn" aria-label="用户菜单"><span class="avatar">{{ initial }}</span><template v-if="vp.isPc.value"><span class="uname">{{ session.user?.username }}</span><UIcon name="chevron" :size="14" /></template></button>
          </NDropdown>
        </div>
      </header>
      <div v-if="vp.isPhone.value && searchOpen" class="msearch">
        <input ref="searchEl" v-model="search" class="input" type="search" enterkeyhint="search" placeholder="搜索设定、章节……" @keydown.enter="doSearch" @keydown.esc="searchOpen = false" />
        <button class="btn" @click="searchOpen = false">取消</button>
      </div>

      <div class="content" :class="{ dim: !!pendingNav && showBar }">
        <div v-if="keyBanner && inWorld" class="banner" :class="keyBanner.cls">
          {{ keyBanner.text }}
          <button v-if="world.keyState === 'locked'" class="btn sm" style="margin-left: 8px" @click="toggleLock">解锁</button>
        </div>
        <div v-if="world.booksUnavailable && inWorld" class="banner">书接口暂不可用（/worlds/{w}/books），书切换为空。</div>
        <div v-if="pendingNav && showBar" class="nav-loading" aria-live="polite"><span class="nav-spin lg" />正在打开…</div>
        <LoadingSkeleton v-if="loading && inWorld" />
        <div v-else-if="loadError" class="banner err">{{ loadError }}</div>
        <RouterView v-else />
      </div>
      <nav v-if="inWorld && vp.isPhone.value" class="tabbar" aria-label="常用页面">
        <RouterLink v-for="t in TABS" :key="t.name" :to="{ name: t.name, params: { world: worldId } }" :class="{ on: tabOn(t.name) }"><UIcon :name="t.icon" :size="21" /><span>{{ t.label }}</span></RouterLink>
        <button :class="{ on: navOpen }" @click="navOpen = true"><UIcon name="menu" :size="21" /><span>更多</span></button>
      </nav>
    </section>

    <HelpDrawer />
    <GuideTour />
    <OwnerCheckDialog />
    <NewWorldModal v-model:show="showNewWorld" />
    <NewBookModal v-model:show="showNewBook" />
  </div>
</template>
