<script setup lang="ts">
import USelect from '@/components/ui/USelect.vue'
// 任务队列（AI 设置与 AI 助手共用）：GET /ai/tasks，取消、重试。有排队或运行中的任务时每 4 秒刷新。
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useMessage } from 'naive-ui'
import { api } from '@/api/client'
import EmptyState from '@/components/EmptyState.vue'
import { TASK_NAME, type AiTask } from './tasks'

const props = defineProps<{ worldId: string; canWrite: boolean; refreshKey?: number }>()
const msg = useMessage()
const items = ref<AiTask[]>([])
const loading = ref(true)
const err = ref('')
const status = ref('')
let timer: number | undefined

const ST: Record<string, [string, string]> = {
  running: ['p-info', '运行中'], queued: ['p-warn', '排队'], done: ['p-ok', '完成'], failed: ['p-err', '失败'], dead: ['p-err', '已放弃'], cancelled: ['', '已取消'],
}
async function load(quiet = false) {
  if (!quiet) loading.value = true
  try {
    items.value = await api.get<AiTask[]>(`/worlds/${props.worldId}/ai/tasks`, { query: { limit: 100, status: status.value || undefined }, quiet: true })
    err.value = ''
  } catch (e) {
    err.value = (e as Error).message
  } finally {
    loading.value = false
  }
}
const active = computed(() => items.value.some((t) => t.status === 'queued' || t.status === 'running'))
onMounted(() => {
  void load()
  timer = window.setInterval(() => active.value && load(true), 4000)
})
onBeforeUnmount(() => window.clearInterval(timer))
watch([status, () => props.refreshKey], () => load())

async function cancel(t: AiTask) {
  try {
    await api.post(`/worlds/${props.worldId}/ai/tasks/${t.id}/cancel`)
    msg.success('已取消')
  } catch (e) {
    msg.error((e as Error).message)
  }
  await load(true)
}
async function retry(t: AiTask) {
  try {
    await api.post(`/worlds/${props.worldId}/ai/tasks/${t.id}/retry`)
    msg.success('已重新排队')
  } catch (e) {
    msg.error((e as Error).message)
  }
  await load(true)
}
function target(t: AiTask) {
  const p = t.payload ?? {}
  if (p.chapter_no) return `第 ${p.chapter_no} 章`
  if (Array.isArray(p.chapter_ids)) return `${p.chapter_ids.length} 个章节`
  if (Array.isArray(p.entity_ids)) return `${p.entity_ids.length} 个设定`
  if (p.chapter_id) return '1 个章节'
  if (p.entity_id) return '1 个设定'
  if (t.kind === 'ask' || t.kind === 'search_body') return '（加密）'
  return '整个世界'
}
const when = (s: string) => new Date(s).toLocaleString()
</script>

<template>
  <div class="card">
    <div class="row" style="margin-bottom: 8px">
      <h3 style="margin: 0">任务队列</h3>
      <USelect v-model="status" inline aria-label="按状态筛选" style="margin-left: auto">
        <option value="">全部状态</option><option value="queued">排队</option><option value="running">运行中</option><option value="done">完成</option><option value="failed">失败</option><option value="dead">已放弃</option><option value="cancelled">已取消</option>
      </USelect>
      <button class="btn sm" @click="load()">刷新</button>
    </div>
    <div v-if="err" class="banner err">{{ err }}</div>
    <EmptyState v-else-if="!loading && !items.length" title="队列是空的" hint="在「AI 助手 → 批量任务」里提交任务，或保存章节时自动触发。" />
    <table v-else>
      <tr><th>#</th><th>任务</th><th>对象</th><th>优先级</th><th>状态</th><th>提交时间</th><th></th></tr>
      <tr v-for="t in items" :key="t.id">
        <td>{{ t.id }}</td>
        <td>{{ TASK_NAME[t.kind] ?? t.kind }} <code class="small muted">{{ t.kind }}</code></td>
        <td class="small">{{ target(t) }}</td>
        <td>{{ t.priority }}</td>
        <td>
          <span class="pill" :class="ST[t.status]?.[0]">{{ ST[t.status]?.[1] ?? t.status }}</span>
          <span v-if="t.n_pending" class="pill p-info" style="margin-left: 4px">{{ t.n_pending }} 条建议待审</span>
          <div v-if="t.error" class="small muted">{{ t.error }}</div>
          <div v-if="t.attempts > 1 && t.status !== 'done'" class="small muted">已尝试 {{ t.attempts }} / {{ t.max_attempts }} 次</div>
        </td>
        <td class="small muted">{{ when(t.created_at) }}</td>
        <td>
          <button v-if="t.status === 'queued' || t.status === 'running'" class="btn sm" @click="cancel(t)">取消</button>
          <button v-else-if="['failed', 'dead', 'cancelled'].includes(t.status) && t.kind !== 'ask' && t.kind !== 'search_body'" class="btn sm" :disabled="!canWrite" @click="retry(t)">重试</button>
        </td>
      </tr>
    </table>
  </div>
</template>
