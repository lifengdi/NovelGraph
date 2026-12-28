<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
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
const userMenu = ref(false)
const search = ref('')
const searchEl = ref<HTMLInputElement>()
const loading = ref(!!route.params.world) // 世界页刷新时先等 enterWorld 取到世界，各页才能放心读 world.current
const loadError = ref('')

const NAV: { name: string; icon: string; label: string }[] = [
  { name: 'world-home', icon: '🏠', label: '世界首页' },
  { name: 'entities', icon: '📇', label: '设定库' },
  { name: 'graph', icon: '🕸', label: '关系图' },
  { name: 'timeline', icon: '📈', label: '时间线' },
  { name: 'map', icon: '🗺', label: '地图' },
  { name: 'outline', icon: '🧭', label: '大纲' },
  { name: 'chapters', icon: '✍', label: '章节' },
  { name: 'foreshadows', icon: '🧵', label: '伏笔看板' },
  { name: 'rules', icon: '⚠', label: '一致性检查' },
  { name: 'codex', icon: '📑', label: '设定本' },
  { name: 'compare', icon: '⚖', label: '对比' },
  { name: 'search', icon: '🔎', label: '检索' },
  { name: 'ai', icon: '🤖', label: 'AI 助手' },
  { name: 'ai-settings', icon: '⚙', label: 'AI 设置' },
  { name: 'io', icon: '📦', label: '导入导出' },
  { name: 'trash', icon: '🗑', label: '回收站' },
  { name: 'settings-basic', icon: '🌐', label: '世界设置' },
]
const ADMIN_NAV = [{ name: 'admin-settings', icon: '🛡', label: '系统管理' }]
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

function onWorldChange(e: Event) {
  const v = (e.target as HTMLSelectElement).value
  if (v === '__new') {
    ;(e.target as HTMLSelectElement).value = worldId.value ?? ''
    showNewWorld.value = true
  } else void router.push({ name: 'world-home', params: { world: v } })
}
function onBookChange(e: Event) {
  const v = (e.target as HTMLSelectElement).value
  if (v === '__new') {
    ;(e.target as HTMLSelectElement).value = world.bookId ?? ''
    showNewBook.value = true
  } else world.selectBook(v)
}
function doSearch() {
  if (worldId.value && search.value.trim()) void router.push({ name: 'search', params: { world: worldId.value }, query: { q: search.value.trim() } })
}
function go(name: string) {
  newMenu.value = false
  userMenu.value = false
  if (worldId.value) void router.push({ name, params: { world: worldId.value } })
}
function toPath(p: string) {
  userMenu.value = false
  void router.push(p)
}
async function toggleLock() {
  if (ring.unlocked) {
    ring.lock()
    ring.skipped = false
    await router.push({ name: 'unlock', query: { redirect: route.fullPath } })
  } else await router.push({ name: 'unlock', query: { redirect: route.fullPath } })
}
async function logout() {
  userMenu.value = false
  await session.logout()
  await router.replace({ name: 'login' })
}

const away = (e: MouseEvent) => {
  const t = e.target as HTMLElement
  if (!t.closest('[data-menu]')) newMenu.value = userMenu.value = false
}
onMounted(() => document.addEventListener('click', away))
onBeforeUnmount(() => document.removeEventListener('click', away))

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
const lockText = computed(() => (ring.unlocked ? '🔓 正文已解锁' : '🔒 正文未解锁'))
</script>

<template>
  <div class="app">
    <aside class="side">
      <div class="logo">NovelGraph<small>小说设定图谱</small></div>
      <nav class="nav" aria-label="主导航">
        <template v-if="inWorld">
          <RouterLink v-for="n in NAV" :key="n.name" :to="{ name: n.name, params: { world: worldId } }" :class="{ on: route.name === n.name || (n.name === 'settings-basic' && String(route.name).startsWith('settings-')) }">
            {{ n.icon }} <span class="t">{{ n.label }}</span>
          </RouterLink>
        </template>
        <template v-if="session.user?.is_admin">
          <div class="sep">管理</div>
          <RouterLink v-for="n in ADMIN_NAV" :key="n.name" :to="{ name: n.name }">{{ n.icon }} <span class="t">{{ n.label }}</span></RouterLink>
        </template>
      </nav>
      <div class="foot">{{ session.user?.username }}<br />{{ world.current ? (world.role === 'owner' ? '所有者' : world.role === 'editor' ? '编辑' : '只读') : '' }}</div>
    </aside>

    <section class="main">
      <header class="top">
        <select class="input" style="width: 160px" aria-label="切换世界" :value="worldId ?? ''" @change="onWorldChange">
          <option v-if="!worldId" value="">选择世界…</option>
          <option v-for="w in world.worlds" :key="w.id" :value="w.id">{{ w.name }}</option>
          <option value="__new">＋ 新建世界…</option>
        </select>
        <select v-if="inWorld" class="input" style="width: 150px" aria-label="切换书" :value="world.bookId ?? ''" @change="onBookChange">
          <option v-if="!world.books.length" value="">（还没有书）</option>
          <option v-for="b in world.books" :key="b.id" :value="b.id">{{ b.name }}</option>
          <option v-if="can.write.value" value="__new">＋ 新建书…</option>
        </select>
        <input ref="searchEl" v-model="search" class="input search" placeholder="搜索设定、章节、意思相近的内容……（⌘K，回车）" @keydown.enter="doSearch" />
        <div class="right">
          <div v-if="inWorld" style="position: relative" data-menu>
            <button class="btn pri" @click="newMenu = !newMenu">＋ 新建</button>
            <div v-if="newMenu" class="card" style="position: absolute; right: 0; top: 40px; width: 150px; z-index: 12; padding: 6px">
              <button v-if="can.write.value" class="btn" style="width: 100%; border: 0; text-align: left" @click="((showNewBook = true), (newMenu = false))">📘 书</button>
              <button v-if="can.write.value" class="btn" style="width: 100%; border: 0; text-align: left" @click="go('chapters')">✍ 章节</button>
              <button v-if="can.write.value" class="btn" style="width: 100%; border: 0; text-align: left" @click="((newMenu = false), router.push({ name: 'entities', params: { world: worldId }, query: { new: String(Date.now()) } }))">📇 设定</button>
              <button class="btn" style="width: 100%; border: 0; text-align: left" @click="((showNewWorld = true), (newMenu = false))">🌐 世界</button>
            </div>
          </div>
          <span class="lock" :class="{ off: !ring.unlocked }" title="点击锁定或解锁正文" role="button" @click="toggleLock">{{ lockText }}</span>
          <NotificationBell />
          <button class="btn" title="帮助与快捷键（?）" aria-label="帮助" @click="ui.helpOpen = true">？</button>
          <div style="position: relative" data-menu>
            <button class="btn" @click="userMenu = !userMenu">👤 {{ session.user?.username }} ▾</button>
            <div v-if="userMenu" class="card" style="position: absolute; right: 0; top: 40px; width: 180px; z-index: 12; padding: 6px">
              <button class="btn" style="width: 100%; border: 0; text-align: left" @click="toPath('/me')">👤 个人设置</button>
              <button v-if="inWorld" class="btn" style="width: 100%; border: 0; text-align: left" @click="go('settings-basic')">🌐 世界设置</button>
              <button v-if="session.user?.is_admin" class="btn" style="width: 100%; border: 0; text-align: left" @click="toPath('/admin')">🛡 系统管理</button>
              <button v-if="inWorld" class="btn" style="width: 100%; border: 0; text-align: left" @click="go('trash')">🗑 回收站</button>
              <button class="btn" style="width: 100%; border: 0; text-align: left" @click="((userMenu = false), toggleLock())">🔒 {{ ring.unlocked ? '锁定正文' : '解锁正文' }}</button>
              <button class="btn" style="width: 100%; border: 0; text-align: left" @click="((ui.theme = ui.theme === 'dark' ? 'light' : 'dark'), (userMenu = false))">{{ ui.dark ? '☀ 浅色主题' : '🌙 深色主题' }}</button>
              <button class="btn" style="width: 100%; border: 0; text-align: left" @click="logout">🚪 退出登录</button>
            </div>
          </div>
        </div>
      </header>

      <div class="content">
        <div v-if="keyBanner && inWorld" class="banner" :class="keyBanner.cls">
          {{ keyBanner.text }}
          <button v-if="world.keyState === 'locked'" class="btn sm" style="margin-left: 8px" @click="toggleLock">解锁</button>
        </div>
        <div v-if="world.booksUnavailable && inWorld" class="banner">书接口暂不可用（/worlds/{w}/books），书切换为空。</div>
        <LoadingSkeleton v-if="loading && inWorld" />
        <div v-else-if="loadError" class="banner err">{{ loadError }}</div>
        <RouterView v-else />
      </div>
    </section>

    <HelpDrawer />
    <GuideTour />
    <OwnerCheckDialog />
    <NewWorldModal v-model:show="showNewWorld" />
    <NewBookModal v-model:show="showNewBook" />
  </div>
</template>
