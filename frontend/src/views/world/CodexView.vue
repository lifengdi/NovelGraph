<script setup lang="ts">
import USelect from '@/components/ui/USelect.vue'
// 设定本：按类型生成表格（字段为列），可导出 Excel。02 文档 6.1。
// 导出：POST /worlds/{w}/export {format:'xlsx'} → 任务完成后下载 /jobs/{id}/download（整个世界一个文件，每类一个工作表）。
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useMessage } from 'naive-ui'
import { api } from '@/api/client'
import { useWorldStore } from '@/stores/world'
import { useCan } from '@/composables/useCan'
import EmptyState from '@/components/EmptyState.vue'
import LoadingSkeleton from '@/components/LoadingSkeleton.vue'
import type { EntityRow } from '@/components/entity/EntityFormModal.vue'
import { errText, useSchemaStore } from '@/components/entity/schemaStore'

const route = useRoute()
const router = useRouter()
const world = useWorldStore()
const { write: canWrite } = useCan()
const sch = useSchemaStore()
const msg = useMessage()
const w = computed(() => route.params.world as string)
const type = ref('')
const rows = ref<EntityRow[]>([])
const loading = ref(true)
const exporting = ref(false)
const bookOnly = ref(false)
const cols = computed(() => sch.fields(type.value))
const extraCols = computed(() => [...new Set(rows.value.flatMap((r) => Object.keys(r.attrs)))].filter((k) => !cols.value.some((c) => c.name === k)))
const fmt = (v: unknown) => (v == null ? '' : Array.isArray(v) ? v.join('、') : typeof v === 'boolean' ? (v ? '是' : '否') : String(v))

async function load() {
  if (!type.value) return
  loading.value = true
  try {
    const out: EntityRow[] = []
    for (;;) {
      const r = await api.get<EntityRow[]>(`/worlds/${w.value}/entities`, { query: { type: type.value, limit: 500, after: out[out.length - 1]?.id } })
      out.push(...r)
      if (r.length < 500) break
    }
    rows.value = out
  } finally {
    loading.value = false
  }
}
onMounted(async () => {
  await sch.load(w.value)
  type.value = sch.byName['人物'] ? '人物' : sch.groups[0]?.types[0]?.type_name ?? ''
})
watch(type, load)

// ---- 列宽：拖表头右边缘调整，按「类型 + 列」记在本机；双击恢复这一列的默认宽度 ----
const MIN_W = 60
const LAST = '简介' // 没手动调过时，由它占满剩余宽度
const columns = computed(() => [
  { key: '@name', name: '名称', w: 150 }, { key: '@aliases', name: '别名', w: 150 },
  ...[...cols.value.map((c) => c.name), ...extraCols.value].map((n) => ({ key: n, name: n, w: 150 })),
  { key: '@tags', name: '标签', w: 130 }, { key: '@summary', name: LAST, w: 320 },
])
const widths = reactive<Record<string, number>>({})
const storeKey = () => `ng_codex_cols:${type.value}`
watch(type, () => {
  for (const k of Object.keys(widths)) delete widths[k]
  try {
    for (const [k, v] of Object.entries(JSON.parse(localStorage.getItem(storeKey()) || '{}'))) if (Number.isFinite(v)) widths[k] = Math.max(MIN_W, v as number)
  } catch { /* 存的内容坏了就用默认宽度 */ }
})
function saveWidths() {
  try {
    if (Object.keys(widths).length) localStorage.setItem(storeKey(), JSON.stringify(widths))
    else localStorage.removeItem(storeKey())
  } catch { /* 本机存储不可用：只在这次有效 */ }
}
const table = ref<HTMLTableElement | null>(null)
const sum = computed(() => columns.value.reduce((n, c) => n + (widths[c.key] ?? c.w), 0))
const flex = computed(() => widths['@summary'] == null)
const tableW = (px: number, fill: boolean) => (fill ? `max(100%, ${px}px)` : `${px}px`)
function setWidth(key: string, w: number | null) {
  if (w == null) delete widths[key]
  else widths[key] = Math.max(MIN_W, Math.round(w))
  saveWidths()
}
const resetWidths = () => {
  for (const k of Object.keys(widths)) delete widths[k]
  saveWidths()
}
function startDrag(e: PointerEvent, i: number) {
  if (e.button) return
  e.preventDefault()
  const h = e.currentTarget as HTMLElement
  const t = table.value!
  const c = columns.value[i]
  const col = t.querySelectorAll('col')[i] as HTMLElement
  const from = (h.parentElement as HTMLElement).offsetWidth
  const rest = sum.value - (widths[c.key] ?? c.w)
  const fill = flex.value && c.key !== '@summary'
  let w = from
  h.setPointerCapture(e.pointerId)
  h.classList.add('on')
  // 拖动中直接改 DOM，松手才写回状态：行多时不用每一帧重渲染整张表
  const move = (ev: PointerEvent) => {
    w = Math.max(MIN_W, Math.round(from + ev.clientX - e.clientX))
    col.style.width = w + 'px'
    t.style.width = tableW(rest + w, fill)
  }
  const end = () => {
    h.removeEventListener('pointermove', move)
    h.removeEventListener('pointerup', end)
    h.removeEventListener('pointercancel', end)
    h.classList.remove('on')
    if (w !== from) setWidth(c.key, w)
  }
  h.addEventListener('pointermove', move)
  h.addEventListener('pointerup', end)
  h.addEventListener('pointercancel', end)
}
function nudge(e: KeyboardEvent, key: string, d: number) {
  setWidth(key, ((e.currentTarget as HTMLElement).parentElement as HTMLElement).offsetWidth + d)
}

async function exportXlsx() {
  exporting.value = true
  try {
    let job = await api.post<{ id: string; status: string; error?: string }>(`/worlds/${w.value}/export`, { format: 'xlsx', book: bookOnly.value ? world.bookId : null })
    for (let i = 0; i < 60 && !['done', 'failed', 'error'].includes(job.status); i++) {
      await new Promise((r) => setTimeout(r, 1000))
      job = await api.get(`/jobs/${job.id}`)
    }
    if (job.status !== 'done') throw new Error(job.error || '导出失败：' + job.status)
    const a = document.createElement('a')
    a.href = `/api/v1/jobs/${job.id}/download`
    a.click()
    msg.success('导出完成，开始下载')
  } catch (e) {
    msg.error(errText(e))
  } finally {
    exporting.value = false
  }
}
</script>

<template>
  <div>
    <div class="row cx-bar" style="margin-bottom: 12px">
      <h2 style="margin: 0">设定本</h2>
      <USelect v-model="type" class="cx-type" style="width: 160px" aria-label="设定类型">
        <optgroup v-for="g in sch.groups" :key="g.name" :label="g.name"><option v-for="t in g.types" :key="t.type_name" :value="t.type_name">{{ t.type_name }}（{{ t.n_entities ?? 0 }}）</option></optgroup>
      </USelect>
      <span class="muted small cx-tip">每个类型一张表，字段是列；点一行打开详情；拖表头右边缘可调列宽，双击恢复。</span>
      <span class="row cx-act" style="margin-left: auto">
        <button v-if="Object.keys(widths).length" class="btn" @click="resetWidths">重置列宽</button>
        <label v-if="world.bookId" class="small"><input v-model="bookOnly" type="checkbox" /> 只导出本书</label>
        <button v-if="canWrite" class="btn pri" :disabled="exporting" @click="exportXlsx">{{ exporting ? '生成中…' : '⬇ 导出 Excel' }}</button>
      </span>
    </div>
    <LoadingSkeleton v-if="loading" :rows="6" />
    <EmptyState v-else-if="!rows.length" :title="`还没有${type}设定`" />
    <div v-else class="card" style="overflow: auto; padding: 0">
      <table ref="table" class="cx-table" :style="{ width: tableW(sum, flex) }">
        <colgroup><col v-for="c in columns" :key="c.key" :style="{ width: c.key === '@summary' && flex ? 'auto' : (widths[c.key] ?? c.w) + 'px' }" /></colgroup>
        <tr>
          <th v-for="(c, i) in columns" :key="c.key" :title="c.name">
            {{ c.name }}
            <span class="cx-grip" role="separator" aria-orientation="vertical" tabindex="0" :aria-label="`调整「${c.name}」列宽`" @pointerdown="startDrag($event, i)" @dblclick="setWidth(c.key, null)" @keydown.left.prevent="nudge($event, c.key, -10)" @keydown.right.prevent="nudge($event, c.key, 10)" />
          </th>
        </tr>
        <tr v-for="r in rows" :key="r.id" class="click" @click="router.push({ name: 'entity-detail', params: { world: w, id: r.id } })">
          <td><b>{{ r.name }}</b></td>
          <td>{{ r.aliases.join('、') }}</td>
          <td v-for="c in cols" :key="c.name">{{ fmt(r.attrs[c.name]) }}</td>
          <td v-for="k in extraCols" :key="k">{{ fmt(r.attrs[k]) }}</td>
          <td>{{ r.tags.join('、') }}</td>
          <td>{{ r.summary }}</td>
        </tr>
      </table>
    </div>
    <div class="muted small" style="margin-top: 6px">共 {{ rows.length }} 条。</div>
  </div>
</template>

<style scoped>
.cx-table { display: table; table-layout: fixed; }
.cx-table th, .cx-table td { white-space: normal; overflow-wrap: anywhere; }
.cx-table th { position: relative; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.cx-grip { position: absolute; top: 0; right: 0; bottom: 0; width: 9px; cursor: col-resize; touch-action: none; user-select: none; border-right: 1px solid var(--line); }
.cx-grip:hover, .cx-grip:focus-visible, .cx-grip.on { border-right: 3px solid var(--brand); outline: none; }
@media (max-width: 767px) {
  .cx-bar h2 { flex: 1 1 100%; }
  .cx-type { flex: 1 1 140px; width: auto !important; min-width: 0; }
  .cx-tip { flex: 1 1 100%; order: 5; }
  .cx-act { margin-left: 0 !important; flex: 1 1 100%; }
  .cx-act .btn { flex: 1; }
}
</style>
