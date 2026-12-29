<script setup lang="ts">
import UModal from '@/components/ui/UModal.vue'
// 保存后 AI 同步（7.7、app9.js）：状态徽标、审核弹窗、自动模式结果与整批撤销（R27）。
import { computed, onBeforeUnmount, reactive, ref, watch } from 'vue'
import { useMessage } from 'naive-ui'
import { api, ApiError } from '@/api/client'
import { aad, b64d, openText, type Dek } from '@/crypto'

interface Sug {
  id: number; task_id: number; attempt: number; seq: number; kind: string; confidence: number | null; status: string
  target: Record<string, any>; evidence: { chapter_id?: string; paras?: number[] } | null; high_risk: boolean
}
interface Batch { id: string; chapter_id: string; mode: string; n_changes: number; undone_at: string | null; created_at: string }
interface Hist { id: number; tbl: string; row_id: string; op: string; after: Record<string, any> | null }
type Status = 'idle' | 'off' | 'skipped' | 'queued' | 'running' | 'done' | 'failed'

const props = defineProps<{ worldId: string; chapterId: string; paragraphs: string[]; idName: Map<string, string>; dekOf: (kv: number) => Dek | undefined; worldKv: number; canWrite: boolean; mode: string }>()
const emit = defineEmits<{ changed: [] }>()
const msg = useMessage()

const status = ref<Status>('idle')
const taskInfo = ref('')
const workerOnline = ref<boolean | null>(null)
const pending = ref<Sug[]>([])
const showReview = ref(false)
const picked = ref<number[]>([])
const busy = ref(false)
const plainOf = reactive<Record<number, string>>({})
const nm = reactive<Record<string, string>>({})
const decided = ref<{ batch_id: string | null; n: number; failed: { id: number; message: string }[] } | null>(null)
const auto = ref<{ batch: Batch; changes: Hist[]; pendingN: number } | null>(null)
const showAuto = ref(false)
const undoConflicts = ref<{ tbl: string; row_id: string; reason: string }[] | null>(null)
const undoTarget = ref<string | null>(null)
let stopped = false
onBeforeUnmount(() => (stopped = true))

const name = (id?: string) => (id ? nm[id] ?? props.idName.get(id) ?? '…' + id.slice(0, 6) : '?')
const wbase = () => `/worlds/${props.worldId}`
const KIND_CAT: Record<string, string> = { set_state: '人物状态', set_attr: '新设定', new_entity: '新设定', merge: '新设定', rename: '新设定', new_relation: '关系', end_relation: '关系', delete_relation: '关系', map_stop: '地图路线', destroy: '物品', new_event: '经历', summary: '摘要', warning: '提醒' }
const TBL_NAME: Record<string, string> = { entity_state: '人物状态', relation: '关系', event: '经历', entity: '新设定', event_role: '事件参与', appearance: '出场', map_feature: '地图', chapter: '章节' }
const OP_NAME: Record<string, string> = { I: '新增', U: '修改', D: '删除' }

function describe(s: Sug): { who: string; lines: string[] } {
  const t = s.target
  switch (s.kind) {
    case 'set_state':
    case 'set_attr':
      return { who: name(t.entity_id), lines: Object.entries(t.attrs ?? {}).map(([k, v]) => `${k}：${t.before?.[k] ?? '—'} → ${typeof v === 'string' ? v : JSON.stringify(v)}`) }
    case 'new_entity': return { who: t.name, lines: [`新建${t.type}「${t.name}」${t.summary ? '：' + t.summary : ''}`] }
    case 'new_relation': return { who: name(t.src), lines: [`${name(t.src)} —${t.type}→ ${name(t.dst)}${t.chapters ? `（第 ${t.chapters[0]} 章起）` : ''}`] }
    case 'end_relation': return { who: '关系', lines: [`结束关系 ${String(t.relation_id).slice(0, 8)}（第 ${t.end_chapter} 章）`] }
    case 'delete_relation': return { who: '关系', lines: [`删除关系 ${String(t.relation_id).slice(0, 8)}`] }
    case 'new_event': return { who: t.title, lines: [`经历：${t.title}`, ...(t.roles ?? []).map((r: any) => `· ${name(r.entity_id)}（${r.role}）`)] }
    case 'map_stop': return { who: name(t.traveler_id), lines: [`路线加一站：${name(t.place_id)}（第 ${t.chapter_no} 章）`] }
    case 'destroy': return { who: name(t.entity_id), lines: ['损毁'] }
    case 'merge': return { who: name(t.keep_id), lines: [`合并：${name(t.drop_id)} → ${name(t.keep_id)}`] }
    case 'rename': return { who: name(t.entity_id), lines: [`改名为「${t.name}」`] }
    case 'summary': return { who: '本章摘要', lines: [plainOf[s.id] ?? '（密文，需要密钥才能显示）'] }
    case 'warning': return { who: t.category === 'ooc' ? '人设偏离' : '设定冲突', lines: [plainOf[s.id] ?? '（密文，需要密钥才能显示）'] }
    default: return { who: s.kind, lines: [JSON.stringify(t)] }
  }
}
const evidenceOf = (s: Sug) => {
  const ps = s.evidence?.paras ?? []
  if (!ps.length) return ''
  const txt = props.paragraphs[ps[0]]
  return `第 ${ps.map((p) => p + 1).join('、')} 段` + (txt ? `：「${txt.length > 40 ? txt.slice(0, 40) + '…' : txt}」` : '')
}

async function decryptAll(list: Sug[]) {
  for (const s of list) {
    if ((s.kind !== 'summary' && s.kind !== 'warning') || plainOf[s.id] !== undefined || !s.target.cipher) continue
    const kv = Number(s.target.key_version ?? props.worldKv)
    const dek = props.dekOf(kv)
    if (!dek) continue
    try {
      const a = s.kind === 'summary' ? aad.chapterSummary(String(s.target.chapter_id ?? props.chapterId), kv) : aad.suggestion(s.task_id, s.attempt, s.seq, kv)
      plainOf[s.id] = await openText(dek, b64d(s.target.cipher), b64d(s.target.nonce), a)
    } catch {
      plainOf[s.id] = '（解密失败）'
    }
  }
}
async function resolveNames(list: Sug[]) {
  const ids = new Set<string>()
  const walk = (v: unknown, k = '') => {
    if (typeof v === 'string' && /^[0-9a-f-]{36}$/.test(v) && /(entity_id|src|dst|keep_id|drop_id|traveler_id|place_id)$/.test(k)) ids.add(v)
    else if (Array.isArray(v)) v.forEach((x) => walk(x, k))
    else if (v && typeof v === 'object') Object.entries(v).forEach(([kk, x]) => walk(x, kk))
  }
  list.forEach((s) => walk(s.target))
  await Promise.all([...ids].filter((i) => !props.idName.has(i) && !nm[i]).map(async (i) => {
    try {
      nm[i] = (await api.get<{ name: string }>(`${wbase()}/entities/${i}/raw`, { quiet: true })).name
    } catch {
      /* 已删除的设定：显示短 id */
    }
  }))
}

async function loadPending(): Promise<Sug[]> {
  try {
    const list = await api.get<Sug[]>(`${wbase()}/ai/suggestions`, { query: { chapter: props.chapterId, status: 'pending', limit: 200 }, quiet: true })
    await Promise.all([resolveNames(list), decryptAll(list)])
    pending.value = list
    return list
  } catch {
    return pending.value
  }
}
watch(() => props.chapterId, () => {
  status.value = 'idle'
  taskInfo.value = ''
  pending.value = []
  auto.value = null
  void loadPending()
}, { immediate: true })

// ---- 触发同步 ----
let knownBatches = new Set<string>()
const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms))
async function trigger(paras: number[]): Promise<{ mode: string; taskId: number | null }> {
  const r = await api.post<{ task_id: number | null; mode: string; skipped?: boolean }>(`${wbase()}/chapters/${props.chapterId}/sync`, { changed_paras: paras })
  if (r.skipped || r.task_id == null) {
    status.value = r.mode === 'off' ? 'off' : 'skipped'
    taskInfo.value = r.mode === 'off' ? '同步已关闭' : '本章没有改动的段落'
    return { mode: r.mode, taskId: null }
  }
  try {
    knownBatches = new Set((await api.get<Batch[]>(`${wbase()}/sync-batches`, { query: { chapter: props.chapterId, limit: 20 }, quiet: true })).map((b) => b.id))
  } catch {
    knownBatches = new Set()
  }
  status.value = 'queued'
  taskInfo.value = `任务 #${r.task_id} 排队中`
  api.get<{ online: boolean }>(`${wbase()}/ai/devices/online`, { quiet: true }).then((o) => (workerOnline.value = o.online)).catch(() => undefined)
  void poll(r.task_id, r.mode)
  return { mode: r.mode, taskId: r.task_id }
}

async function poll(tid: number, mode: string) {
  const until = Date.now() + 15 * 60_000
  while (!stopped && Date.now() < until) {
    await sleep(2000)
    try {
      const ts = await api.get<{ id: number; status: string; error: string | null }[]>(`${wbase()}/ai/tasks`, { query: { kind: 'sync_chapter', limit: 30 }, quiet: true })
      const t = ts.find((x) => x.id === tid)
      if (!t) continue
      if (t.status === 'queued') {
        status.value = 'queued'
        taskInfo.value = `任务 #${tid} 排队中${workerOnline.value === false ? '（本地 Worker 不在线，上线后才会处理）' : ''}`
      } else if (t.status === 'running') {
        status.value = 'running'
        taskInfo.value = `任务 #${tid} 分析中`
      } else if (t.status === 'done') {
        status.value = 'done'
        taskInfo.value = `任务 #${tid} 已完成`
        await finish(mode)
        return
      } else {
        status.value = 'failed'
        taskInfo.value = `任务 #${tid} ${t.status === 'cancelled' ? '已取消' : '失败'}${t.error ? '：' + t.error : ''}`
        return
      }
    } catch {
      /* 网络抖动：下一轮再试 */
    }
  }
}

async function finish(mode: string) {
  const list = await loadPending()
  emit('changed')
  if (mode === 'auto') {
    try {
      const bs = await api.get<Batch[]>(`${wbase()}/sync-batches`, { query: { chapter: props.chapterId, limit: 20 }, quiet: true })
      const b = bs.find((x) => !knownBatches.has(x.id) && x.mode === 'auto' && !x.undone_at)
      if (b) {
        const d = await api.get<{ changes: Hist[] }>(`/sync-batches/${b.id}`, { quiet: true })
        auto.value = { batch: b, changes: d.changes, pendingN: list.length }
        showAuto.value = true
        return
      }
    } catch {
      /* 读不到批次就走审核流程 */
    }
  }
  if (list.length) openReview()
  else msg.info('分析完成：本章没有需要同步的设定变化')
}

function openReview() {
  picked.value = pending.value.filter((s) => s.kind !== 'warning' && !s.high_risk && (s.confidence ?? 0) >= 0.8).map((s) => s.id)
  decided.value = null
  showReview.value = true
}
async function decide(accept: boolean) {
  const ids = [...picked.value]
  if (!ids.length) return msg.warning('没有勾选')
  busy.value = true
  try {
    if (accept) {
      const r = await api.post<{ batch_id: string | null; accepted: number; results: { id: number; ok: boolean; message?: string }[] }>(`${wbase()}/ai/suggestions/accept`, { ids, chapter_id: props.chapterId })
      const failed = r.results.filter((x) => !x.ok).map((x) => ({ id: x.id, message: x.message ?? '失败' }))
      decided.value = { batch_id: r.batch_id, n: r.accepted, failed }
      msg.success(`已写入 ${r.accepted} 条` + (failed.length ? `，${failed.length} 条失败` : ''))
    } else {
      const r = await api.post<{ rejected: number }>(`${wbase()}/ai/suggestions/reject`, { ids })
      msg.success(`已拒绝 ${r.rejected} 条`)
    }
    picked.value = []
    await loadPending()
    emit('changed')
  } catch (e) {
    msg.error((e as Error).message)
  } finally {
    busy.value = false
  }
}

async function undo(bid: string, force = false) {
  busy.value = true
  try {
    const r = await api.post<{ undone: number; skipped: unknown[] }>(`/sync-batches/${bid}/undo`, undefined, { query: force ? { force: true } : undefined })
    msg.success(`已撤销 ${r.undone} 条` + (r.skipped.length ? `，跳过 ${r.skipped.length} 条冲突` : ''))
    undoConflicts.value = null
    undoTarget.value = null
    showAuto.value = false
    if (decided.value?.batch_id === bid) decided.value = { ...decided.value, batch_id: null }
    if (auto.value?.batch.id === bid) auto.value = null
    emit('changed')
  } catch (e) {
    if (e instanceof ApiError && e.code === 'undo_conflict') {
      undoConflicts.value = (e.details.conflicts as typeof undoConflicts.value) ?? []
      undoTarget.value = bid
    } else msg.error((e as Error).message)
  } finally {
    busy.value = false
  }
}

const badge = computed<[string, string]>(() => {
  const m = props.mode === 'auto' ? '自动保存' : props.mode === 'off' ? '关闭' : '人工审核'
  const map: Record<Status, [string, string]> = { idle: ['p-info', `同步：${m}`], off: ['p-warn', '同步已关闭'], skipped: ['p-info', taskInfo.value || '无改动'], queued: ['p-warn', taskInfo.value], running: ['p-info', taskInfo.value], done: ['p-ok', taskInfo.value], failed: ['p-err', taskInfo.value] }
  return map[status.value]
})
defineExpose({ trigger, loadPending, openReview })
</script>

<template>
  <span class="row" style="gap: 6px">
    <span class="pill" :class="badge[0]" data-testid="sync-badge" :title="'世界的同步模式：' + mode">{{ badge[1] }}</span>
    <button v-if="pending.length" class="btn sm" data-testid="pending-btn" @click="openReview">待审核 <span class="badge">{{ pending.length }}</span></button>
    <button v-if="auto" class="btn sm" @click="showAuto = true">自动写入记录</button>
  </span>

  <!-- 审核弹窗 -->
  <UModal v-model:show="showReview">
    <div class="card" style="width: min(1000px, 100%)" role="dialog" aria-label="章节同步待审核">
      <h3>章节同步 · 待审核 <span class="muted small">{{ pending.length }} 条</span></h3>
      <p class="small muted">勾选要写入的变更。高风险（死亡、损毁、跌境、结束或删除关系、合并、改名）默认不勾选，永远需要人工确认。写入后可以整批撤销。</p>
      <div class="sy-scroll">
        <table class="sy-review">
          <tr><th style="width: 30px"></th><th style="width: 90px">类型</th><th>变更</th><th>依据</th><th style="width: 60px">置信度</th></tr>
          <tr v-for="s in pending" :key="s.id" :data-kind="s.kind" :style="s.high_risk ? 'background:var(--errbg)' : ''">
            <td><input v-model="picked" type="checkbox" :value="s.id" :disabled="!canWrite" /></td>
            <td><span class="pill" :class="s.high_risk ? 'p-err' : s.kind === 'warning' ? 'p-warn' : 'p-info'">{{ KIND_CAT[s.kind] ?? s.kind }}</span><div v-if="s.high_risk" class="small" style="color: var(--err)">高风险</div></td>
            <td class="small"><b>{{ describe(s).who }}</b><div v-for="(l, i) in describe(s).lines" :key="i" style="white-space: pre-wrap">{{ l }}</div></td>
            <td class="small muted">{{ evidenceOf(s) }}</td>
            <td>{{ s.confidence == null ? '—' : Math.round(s.confidence * 100) + '%' }}</td>
          </tr>
          <tr v-if="!pending.length"><td colspan="5" class="muted">没有待审核的变更</td></tr>
        </table>
      </div>
      <div v-if="decided" class="banner small" style="margin-top: 8px">
        已写入 {{ decided.n }} 条。
        <button v-if="decided.batch_id" class="btn sm" :disabled="busy" @click="undo(decided.batch_id)">撤销这一批</button>
        <div v-for="f in decided.failed" :key="f.id" style="color: var(--err)">#{{ f.id }}：{{ f.message }}</div>
      </div>
      <div v-if="undoConflicts && undoTarget === decided?.batch_id" class="banner err small">
        这批变更里有 {{ undoConflicts.length }} 处在同步之后被改过：
        <div v-for="(c, i) in undoConflicts" :key="i">· {{ TBL_NAME[c.tbl] ?? c.tbl }} {{ c.row_id.slice(0, 8) }}（{{ c.reason === 'missing' ? '已不存在' : '已被修改' }}）</div>
        <button class="btn sm" :disabled="busy" @click="undo(undoTarget!, true)">强制撤销（跳过冲突项）</button>
      </div>
      <div class="row" style="margin-top: 12px">
        <button class="btn pri" :disabled="busy || !picked.length || !canWrite" data-testid="accept-btn" @click="decide(true)">写入勾选的（{{ picked.length }}）</button>
        <button class="btn" :disabled="busy || !picked.length || !canWrite" @click="decide(false)">拒绝勾选的</button>
        <button class="btn" @click="picked = pending.map((s) => s.id)">全选</button>
        <button class="btn" @click="showReview = false">稍后再审</button>
      </div>
    </div>
  </UModal>

  <!-- 自动模式结果 -->
  <UModal v-if="auto" v-model:show="showAuto">
    <div class="card" style="width: min(900px, 100%)" role="dialog" aria-label="自动同步结果">
      <h3>同步完成</h3>
      <p>
        <span class="pill p-ok" data-testid="auto-n">已自动写入 {{ auto.batch.n_changes }} 条</span>
        <span class="pill p-warn" style="margin-left: 6px">待人工审核 {{ pending.length }} 条</span>
        <span class="muted small" style="margin-left: 6px">（置信度不够，或属于高风险）</span>
      </p>
      <div class="sy-scroll">
        <table>
          <tr><th>对象</th><th>操作</th><th>内容</th></tr>
          <tr v-for="c in auto.changes" :key="c.id">
            <td>{{ TBL_NAME[c.tbl] ?? c.tbl }}</td><td>{{ OP_NAME[c.op] ?? c.op }}</td>
            <td class="small">{{ c.after?.name ?? c.after?.title ?? (c.after?.attrs ? Object.entries(c.after.attrs).map(([k, v]) => k + '：' + v).join('；') : c.after?.type ?? c.row_id.slice(0, 8)) }}</td>
          </tr>
        </table>
      </div>
      <div v-if="undoConflicts && undoTarget === auto.batch.id" class="banner err small" data-testid="undo-conflicts">
        撤销会覆盖同步之后被改过的 {{ undoConflicts.length }} 处：
        <div v-for="(c, i) in undoConflicts" :key="i">· {{ TBL_NAME[c.tbl] ?? c.tbl }} {{ c.row_id.slice(0, 8) }}（{{ c.reason === 'missing' ? '已不存在' : '已被修改' }}）</div>
        <button class="btn sm" :disabled="busy" data-testid="force-undo" @click="undo(auto.batch.id, true)">强制撤销（跳过冲突项）</button>
      </div>
      <div class="row" style="margin-top: 12px">
        <button v-if="pending.length" class="btn pri" @click="showAuto = false; openReview()">去审核 {{ pending.length }} 条</button>
        <button class="btn" :disabled="busy || !canWrite" data-testid="undo-batch" @click="undo(auto.batch.id)">撤销这次自动写入</button>
        <button class="btn" @click="showAuto = false">关闭</button>
      </div>
    </div>
  </UModal>
</template>

<style scoped>
.sy-scroll { max-height: 52vh; overflow: auto; }
@media (max-width: 767px) {
  .sy-scroll { max-height: 56dvh; }
  /* 审核表在手机上改成一条一张卡 */
  .sy-review, .sy-review tbody { display: block; }
  .sy-review tr:first-child { display: none; }
  .sy-review tr[data-kind] { display: grid; grid-template-columns: 32px 1fr auto; gap: 4px 8px; padding: 10px 6px; border-bottom: 1px solid var(--line); }
  .sy-review tr[data-kind] td { display: block; padding: 0; border: 0; }
  .sy-review tr[data-kind] td:nth-child(1) { grid-row: 1 / span 3; }
  .sy-review tr[data-kind] td:nth-child(1) input { width: 22px; height: 22px; }
  .sy-review tr[data-kind] td:nth-child(2) { grid-column: 2; }
  .sy-review tr[data-kind] td:nth-child(3) { grid-column: 2 / span 2; }
  .sy-review tr[data-kind] td:nth-child(4) { grid-column: 2 / span 2; }
  .sy-review tr[data-kind] td:nth-child(5) { grid-column: 3; grid-row: 1; }
}
</style>
