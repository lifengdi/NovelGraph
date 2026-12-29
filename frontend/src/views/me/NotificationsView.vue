<script setup lang="ts">
// 个人设置 · 通知（演示页 drawMe"通知"）：通知中心（GET /notifications、POST /notifications/read）+ 通知偏好（notify）。
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { useMessage } from 'naive-ui'
import { api } from '@/api/client'
import type { Notice } from '@/api/types'
import { useNotificationStore } from '@/stores/notifications'
import type { UserSettings } from '@/composables/useUserPrefs'
import EmptyState from '@/components/EmptyState.vue'
import LoadingSkeleton from '@/components/LoadingSkeleton.vue'
import MeFrame from '@/components/fd/C/MeFrame.vue'
import { ago, errText, fmtTime } from '@/components/fd/C/util'

interface Page { items: Notice[]; total: number; unread: number }
type Notify = UserSettings['notify']

const KIND: Record<string, [string, string]> = {
  ai_task_done: ['AI 任务', 'p-ok'], ai_task_failed: ['AI 任务失败', 'p-err'], sync_review: ['同步待审核', 'p-warn'], rule_error: ['一致性错误', 'p-err'],
  member_join: ['成员加入', 'p-info'], member_waiting_key: ['等待授权', 'p-warn'], backup_fail: ['备份失败', 'p-err'], foreshadow_due: ['伏笔超期', 'p-warn'],
  account_delete_failed: ['注销失败', 'p-err'],
}
const EVENTS: Array<[keyof Notify, string]> = [
  ['ai_task', 'AI 任务完成或失败'], ['sync_review', '章节同步待审核'], ['rule_error', '新的一致性错误'], ['member_join', '成员加入、等待授权'],
  ['foreshadow_due', '伏笔即将超期'], ['backup_fail', '备份失败（管理员）'],
]
const PAGE = 30

const router = useRouter()
const msg = useMessage()
const store = useNotificationStore()
const page = ref<Page | null>(null)
const items = ref<Notice[]>([])
const onlyUnread = ref(false)
const err = ref('')
const more = ref(false)
const hasMore = computed(() => !!page.value && items.value.length < page.value.total)

async function load(reset = true) {
  if (reset) items.value = []
  more.value = !reset
  try {
    const r = await api.get<Page>('/notifications', { query: { limit: PAGE, offset: items.value.length, unread: onlyUnread.value || undefined } })
    page.value = r
    items.value = [...items.value, ...r.items]
  } catch (e) {
    err.value = errText(e)
  } finally {
    more.value = false
  }
}
async function open(n: Notice) {
  if (!n.read_at) await markOne(n)
  if (n.link) await router.push(n.link).catch(() => undefined)
}
async function markOne(n: Notice) {
  try {
    await api.post('/notifications/read', { ids: [n.id] })
    n.read_at = new Date().toISOString()
    if (page.value) page.value.unread = Math.max(0, page.value.unread - 1)
    void store.refresh()
  } catch (e) {
    msg.error(errText(e))
  }
}
async function markAll() {
  try {
    await api.post('/notifications/read', { all: true })
    msg.success('已全部标为已读')
    await load()
    void store.refresh()
  } catch (e) {
    msg.error(errText(e))
  }
}

// ---- 通知偏好 ----
const notify = ref<Notify | null>(null)
const hook = ref('')
const saving = ref(false)
async function loadNotify() {
  try {
    notify.value = (await api.get<UserSettings>('/me/settings')).notify
    hook.value = notify.value.webhook_url ?? ''
  } catch (e) {
    err.value = errText(e)
  }
}
async function saveNotify(patch: Partial<Notify>) {
  saving.value = true
  try {
    notify.value = (await api.put<UserSettings>('/me/settings', { notify: patch })).notify
    msg.success('已保存', { duration: 1000 })
  } catch (e) {
    msg.error(errText(e))
    await loadNotify()
  } finally {
    saving.value = false
  }
}
const saveHook = () => saveNotify({ webhook_url: hook.value.trim() || null })

onMounted(() => {
  void load()
  void loadNotify()
})
</script>

<template>
  <MeFrame>
    <div class="card">
      <div class="row" style="margin-bottom: 8px">
        <h3 style="margin: 0">通知中心 <span v-if="page && page.unread" class="pill p-warn" data-testid="unread">{{ page.unread }} 条未读</span></h3>
        <label class="small" style="margin-left: auto"><input v-model="onlyUnread" type="checkbox" data-testid="only-unread" @change="load()"> 只看未读</label>
        <button class="btn sm" :disabled="!page?.unread" data-testid="mark-all" @click="markAll">全部标为已读</button>
      </div>
      <div v-if="err" class="banner err" role="alert">{{ err }}</div>
      <LoadingSkeleton v-else-if="!page" />
      <EmptyState v-else-if="!items.length" :title="onlyUnread ? '没有未读通知' : '还没有通知'" hint="AI 任务结果、同步待审核、成员加入等会出现在这里" />
      <table v-else data-testid="notices">
        <thead><tr><th style="width: 110px">类型</th><th>内容</th><th style="width: 150px">时间</th><th style="width: 70px"></th></tr></thead>
        <tbody>
          <tr v-for="n in items" :key="n.id" :style="n.read_at ? 'opacity:.65' : ''">
            <td><span class="pill" :class="KIND[n.kind]?.[1] ?? 'p-info'">{{ KIND[n.kind]?.[0] ?? n.kind }}</span></td>
            <td>
              <a v-if="n.link" href="#" :style="n.read_at ? '' : 'font-weight:600'" @click.prevent="open(n)">{{ n.title }}</a>
              <span v-else :style="n.read_at ? '' : 'font-weight:600'">{{ n.title }}</span>
            </td>
            <td :title="fmtTime(n.created_at)">{{ ago(n.created_at) }}</td>
            <td><button v-if="!n.read_at" class="btn sm" @click="markOne(n)">已读</button></td>
          </tr>
        </tbody>
      </table>
      <div v-if="hasMore" class="row" style="justify-content: center; margin-top: 8px"><button class="btn sm" :disabled="more" @click="load(false)">加载更多（{{ items.length }}/{{ page?.total }}）</button></div>
    </div>

    <div class="card" style="margin-top: 12px">
      <h3>通知偏好</h3>
      <LoadingSkeleton v-if="!notify" :rows="3" />
      <template v-else>
        <table>
          <thead><tr><th>事件</th><th style="width: 140px">站内通知 / Webhook</th></tr></thead>
          <tbody>
            <tr v-for="[k, n] in EVENTS" :key="k">
              <td>{{ n }}</td>
              <td><input type="checkbox" :checked="!!notify[k]" :disabled="saving" :data-testid="'n-' + k" :aria-label="n" @change="saveNotify({ [k]: ($event.target as HTMLInputElement).checked })"></td>
            </tr>
          </tbody>
        </table>
        <form class="row" style="margin-top: 8px" @submit.prevent="saveHook">
          Webhook 地址 <input v-model="hook" class="input" style="flex: 1; min-width: min(260px, 100%)" maxlength="500" placeholder="https://…（可空）" data-testid="webhook">
          <button class="btn sm pri" :disabled="saving">保存</button>
        </form>
        <p class="small muted">开启的事件同时发到站内通知和 Webhook（填了地址才会发）。</p>
      </template>
    </div>
  </MeFrame>
</template>
