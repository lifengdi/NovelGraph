<script setup lang="ts">
// 导出任务列表：云端任务（GET /jobs）+ 本地 Worker 任务（export_full），有进行中的任务时每 3 秒轮询。
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { api } from '@/api/client'
import { useWorldStore } from '@/stores/world'
import EmptyState from '@/components/EmptyState.vue'
import { fmtBytes, fmtTime } from './util'
interface Job { id: string; kind: string; status: string; params: Record<string, unknown>; size_bytes: number | null; error: string | null; created_at: string; expires_at: string | null; has_file: boolean }
interface Task { id: number; kind: string; status: string; error: string | null; created_at: string; finished_at: string | null; payload: Record<string, unknown> }
const ST: Record<string, [string, string]> = {
  queued: ['排队中', 'p-info'], running: ['生成中', 'p-warn'], done: ['已完成', 'p-ok'], failed: ['失败', 'p-err'], cancelled: ['已取消', 'p-info'], dead: ['已放弃', 'p-err'],
}
const NAME: Record<string, string> = { markdown: 'Markdown 文件夹', json: 'JSON 全量', csv: 'CSV', xlsx: 'Excel 设定表', graphml: 'GraphML', cypher: 'Cypher', docx: 'docx 成稿', epub: 'EPUB 成稿' }

const world = useWorldStore()
const jobs = ref<Job[]>([])
const tasks = ref<Task[]>([])
const loading = ref(true)
let timer: number | undefined
const wid = () => world.current!.id
const active = computed(() => jobs.value.some((j) => ['queued', 'running'].includes(j.status)) || tasks.value.some((t) => ['queued', 'running'].includes(t.status)))
async function load() {
  try {
    ;[jobs.value, tasks.value] = await Promise.all([
      api.get<Job[]>('/jobs', { query: { world: wid(), kind: 'export', limit: 20 }, quiet: true }),
      api.get<Task[]>(`/worlds/${wid()}/ai/tasks`, { query: { kind: 'export_full', limit: 20 }, quiet: true }),
    ])
  } finally {
    loading.value = false
  }
  poll()
}
function poll() {
  clearTimeout(timer)
  if (active.value) timer = window.setTimeout(load, 3000)
}
const bookName = (id: unknown) => (id ? (world.books.find((b) => b.id === id)?.name ?? '某本书') : '全部书')

onMounted(load)
onBeforeUnmount(() => clearTimeout(timer))
defineExpose({ load })
</script>

<template>
  <div class="card">
    <h3>导出任务 <span v-if="active" class="small muted">· 自动刷新中</span></h3>
    <div v-if="!loading && !jobs.length && !tasks.length"><EmptyState title="还没有导出任务" icon="📤" /></div>
    <table v-else-if="!loading">
      <thead><tr><th>内容</th><th>范围</th><th>创建时间</th><th>状态</th><th>大小</th><th></th></tr></thead>
      <tbody>
        <tr v-for="t in tasks" :key="'t' + t.id">
          <td>{{ NAME[String(t.payload.format)] ?? t.payload.format }} <span class="pill p-info">本地 Worker</span></td>
          <td class="small">{{ bookName(t.payload.book_id) }}</td><td class="small">{{ fmtTime(t.created_at) }}</td>
          <td><span :class="['pill', (ST[t.status] ?? ['', ''])[1]]">{{ (ST[t.status] ?? [t.status])[0] }}</span></td>
          <td class="small muted">—</td>
          <td class="small"><span v-if="t.error" style="color: var(--err)">{{ t.error }}</span><span v-else-if="t.status === 'done'" class="muted">已写到 Worker 本地导出目录</span><span v-else-if="t.status === 'queued'" class="muted">等待 Worker 领取</span></td>
        </tr>
        <tr v-for="j in jobs" :key="j.id">
          <td>{{ NAME[String(j.params.format)] ?? j.params.format }} <span class="pill p-info">云端</span></td>
          <td class="small">{{ bookName(j.params.book) }}</td><td class="small">{{ fmtTime(j.created_at) }}</td>
          <td><span :class="['pill', (ST[j.status] ?? ['', ''])[1]]">{{ (ST[j.status] ?? [j.status])[0] }}</span></td>
          <td class="small">{{ fmtBytes(j.size_bytes) }}</td>
          <td class="small"><a v-if="j.status === 'done' && j.has_file" :href="`/api/v1/jobs/${j.id}/download`" download>下载</a>
            <span v-else-if="j.error" style="color: var(--err)">{{ j.error }}</span><span v-if="j.expires_at && j.status === 'done'" class="muted"> · {{ fmtTime(j.expires_at) }} 过期</span></td>
        </tr>
      </tbody>
    </table>
  </div>
</template>
