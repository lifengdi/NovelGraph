<script setup lang="ts">
import USelect from '@/components/ui/USelect.vue'
// 导入：上传 → 预览（新增 / 疑似重复 / 字段冲突 …）→ 逐条或批量 create / merge / skip → 提交（一个事务写入，可回滚到历史）。
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useMessage } from 'naive-ui'
import { api } from '@/api/client'
import { useWorldStore } from '@/stores/world'
import { useSessionStore } from '@/stores/session'
import { useCan } from '@/composables/useCan'
import ConfirmDialog from '@/components/ConfirmDialog.vue'
import { errText, fmtBytes, fmtTime } from './util'

interface Diff { field: string; old: unknown; new: unknown }
interface Item {
  idx: number; type: string; name: string; id?: string | null; group?: string | null; source?: { file?: string } | null; status: string; action: string
  diffs: Diff[]; existing: { id: string; version: number; name: string } | null; similar: { id: string; name: string; score: number }[]; note?: string
}
interface Rel { id?: string; src_name: string; dst_name: string; type: string; book?: string; status: string }
interface Preview {
  summary: Record<string, number> & { outline?: Record<string, number> }; format: string; items: Item[]; relations: Rel[]; unparsed: { file?: string; line?: number; text?: string; reason?: string }[]
}
interface Job { id: string; status: string; error: string | null; params: Record<string, unknown>; created_by: string; created_at: string }

const STATUS: Record<string, { name: string; cls: string }> = {
  new: { name: '新增', cls: 'p-ok' }, duplicate: { name: '疑似重复', cls: 'p-warn' }, conflict: { name: '字段冲突', cls: 'p-err' },
  update: { name: '可更新', cls: 'p-info' }, unchanged: { name: '无变化', cls: 'p-info' }, trashed: { name: '在回收站', cls: 'p-warn' },
}
const ACT: Record<string, string> = { create: '新建', merge: '合并', skip: '跳过' }

const world = useWorldStore()
const { write: canWrite } = useCan()
const msg = useMessage()
const file = ref<File | null>(null)
const job = ref<Job | null>(null)
const pv = ref<Preview | null>(null)
const choice = ref<Record<number, string>>({})
const fields = ref<Record<number, string[]>>({})
const open = ref<Set<number>>(new Set())
const tab = ref('new')
const bookId = ref('')
const withRel = ref(true)
const busy = ref(false)
const err = ref('')
const result = ref<Record<string, any> | null>(null)
const confirm = ref(false)
const waiting = ref(false)          // 任务在后台排队 / 解析中，正在轮询
const pending = ref<Job[]>([])      // 之前上传过、还没提交的导入任务
let alive = true

const wid = () => world.current!.id
const counts = computed(() => pv.value?.summary ?? {})
const tabs = computed(() => ['new', 'duplicate', 'conflict', 'update', 'unchanged', 'trashed'].filter((k) => ['new', 'duplicate', 'conflict'].includes(k) || counts.value[k]))
const shown = computed(() => pv.value?.items.filter((i) => i.status === tab.value) ?? [])
const act = (i: Item) => choice.value[i.idx] ?? i.action
const tally = computed(() => {
  const t: Record<string, number> = { create: 0, merge: 0, skip: 0 }
  for (const i of pv.value?.items ?? []) t[act(i)]++
  return t
})

function pick(e: Event) {
  file.value = (e.target as HTMLInputElement).files?.[0] ?? null
  pv.value = null; job.value = null; result.value = null; err.value = ''
}

async function loadPending() {
  try {
    const me = useSessionStore().user?.id
    const js = await api.get<Job[]>('/jobs', { query: { world: wid(), kind: 'import', limit: 20 }, quiet: true })
    pending.value = js.filter((j) => j.created_by === me && ['queued', 'running', 'done'].includes(j.status) && !j.params.committed && !j.params.committing)
  } catch {
    /* 只是便捷入口，拿不到就不显示 */
  }
}

/** 取预览；任务还在后台解析就每 3 秒查一次，直到完成或失败。 */
async function waitPreview(id: string) {
  try {
    while (alive && job.value?.id === id) {
      const r = await api.get<{ job: Job; preview: Preview | null }>(`/worlds/${wid()}/import/${id}`, { query: { limit: 2000 } })
      if (!alive || job.value?.id !== id) return
      job.value = r.job
      if (r.preview) {
        pv.value = r.preview
        choice.value = {}; fields.value = {}; open.value = new Set()
        tab.value = ['new', 'duplicate', 'conflict', 'update', 'unchanged', 'trashed'].find((k) => r.preview!.summary[k]) ?? 'new'
        return
      }
      if (!['queued', 'running'].includes(r.job.status)) throw new Error(r.job.error || '解析失败')
      waiting.value = true
      await new Promise((ok) => setTimeout(ok, 3000))
    }
  } finally {
    waiting.value = false
  }
}

async function run(start: () => Promise<Job>) {
  busy.value = true; err.value = ''; pv.value = null; result.value = null; job.value = null
  try {
    job.value = await start()
    await waitPreview(job.value.id)
  } catch (e) {
    err.value = errText(e)
  } finally {
    busy.value = false
    void loadPending()
  }
}

function upload() {
  if (!file.value) return
  const fd = new FormData()
  fd.append('file', file.value)
  return run(() => api.post<Job>(`/worlds/${wid()}/import`, fd))
}
/** 接着处理之前上传的任务；还在排队的立即解析，不等后台。 */
const resume = (j: Job) => run(() => api.post<Job>(`/worlds/${wid()}/import/${j.id}/parse`))

onMounted(() => { if (canWrite.value) void loadPending() })
onBeforeUnmount(() => { alive = false })

/** 没有要写的设定时，包里有大纲 / 章节或新关系也能提交。 */
const canCommit = computed(() => {
  const s = pv.value?.summary
  return !!s && (tally.value.create + tally.value.merge > 0 || !!s.outline?.books || (withRel.value && s.relations_new > 0))
})

function setAct(i: Item, a: string) {
  choice.value = { ...choice.value, [i.idx]: a }
  if (a === 'merge' && !fields.value[i.idx]) fields.value[i.idx] = i.diffs.map((d) => d.field)
}
function batch(status: string, a: string) {
  for (const i of pv.value!.items) if (i.status === status && (a !== 'merge' || i.existing)) setAct(i, a)
}
function toggle(i: Item) {
  const s = new Set(open.value)
  s.has(i.idx) ? s.delete(i.idx) : s.add(i.idx)
  open.value = s
}
function toggleField(i: Item, f: string) {
  const cur = new Set(fields.value[i.idx] ?? i.diffs.map((d) => d.field))
  cur.has(f) ? cur.delete(f) : cur.add(f)
  fields.value[i.idx] = [...cur]
}
// 预览分区的折叠状态（设定默认展开，其余默认折叠）
const secOpen = ref({ items: true, rels: false, unparsed: false })
const onSec = (k: keyof typeof secOpen.value, e: Event) => { secOpen.value[k] = (e.target as HTMLDetailsElement).open }
const allSec = (v: boolean) => { secOpen.value = { items: v, rels: v, unparsed: v } }
/** 这一行有没有可展开的内容（差异 / 相似设定）。 */
const hasMore = (i: Item) => !i.note && (i.diffs.length > 0 || i.similar.length > 0)
/** 展开 / 收起当前分类里所有行的差异。 */
function expandAll(v: boolean) {
  const s = new Set(open.value)
  for (const i of shown.value) if (hasMore(i)) v ? s.add(i.idx) : s.delete(i.idx)
  open.value = s
}
const fieldOn = (i: Item, f: string) => (fields.value[i.idx] ?? i.diffs.map((d) => d.field)).includes(f)
const show = (v: unknown) => (v == null || v === '' ? '（空）' : Array.isArray(v) ? v.join('、') : typeof v === 'object' ? JSON.stringify(v) : String(v))

async function commit() {
  confirm.value = false
  if (!pv.value || !job.value) return
  busy.value = true
  try {
    const actions: Record<string, unknown> = {}
    for (const i of pv.value.items) {
      const a = act(i)
      actions[String(i.idx)] = a === 'merge' && i.existing ? { action: 'merge', fields: fields.value[i.idx] ?? i.diffs.map((d) => d.field), version: i.existing.version } : a
    }
    result.value = await api.post<Record<string, any>>(`/worlds/${wid()}/import/${job.value.id}/commit`, { default: 'auto', actions, book: bookId.value || null, relations: withRel.value })
    msg.success('已导入，并记入历史')
    pv.value = null
    void loadPending()
  } catch (e) {
    msg.error(errText(e))
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <div class="card">
    <h3>导入</h3>
    <p class="muted small">支持：NovelGraph 导出包（zip / Markdown / JSON）、设定 Markdown（例如 books/ 目录打包的 zip）、JSON、CSV。上限 20MB。</p>
    <div class="row">
      <input type="file" accept=".md,.markdown,.zip,.json,.csv" aria-label="选择导入文件" :disabled="!canWrite" @change="pick" />
      <button class="btn pri" :disabled="!file || busy || !canWrite" @click="upload">{{ busy && !pv ? '解析中…' : '上传并预览' }}</button>
    </div>
    <p v-if="!canWrite" class="small muted">只有编辑者和所有者可以导入。</p>
    <p v-if="waiting" class="small muted">文件已上传，正在后台解析，完成后会自动显示预览…</p>
    <div class="err-text">{{ err }}</div>
    <div v-if="pending.length && !pv && !busy" class="small" style="margin-top: 8px">
      <b>还没完成的导入</b>
      <div v-for="j in pending" :key="j.id" class="row" style="margin-top: 4px">
        <span>{{ j.params.filename }} · {{ fmtBytes(Number(j.params.bytes)) }} · {{ fmtTime(j.created_at) }}</span>
        <button class="btn sm" @click="resume(j)">{{ j.status === 'done' ? '查看预览' : '继续解析' }}</button>
      </div>
    </div>

    <div v-if="result" class="card" style="margin-top: 10px; border-color: var(--ok)">
      导入完成：<template v-for="(v, k) in result" :key="k"><span v-if="typeof v === 'number'" class="pill p-ok" style="margin-right: 6px">{{ ({ created: '新建', merged: '合并', skipped: '跳过', relations: '关系' } as Record<string, string>)[k] ?? k }} {{ v }}</span></template>
      <div v-if="result.relations && typeof result.relations === 'object'" class="small" style="margin-top: 4px">关系：新建 {{ (result.relations as any).created }} · 跳过 {{ (result.relations as any).skipped }} · 对不上 {{ (result.relations as any).unresolved }}</div>
      <div v-if="result.outline" class="small" style="margin-top: 4px">大纲：新建书 {{ (result.outline as any).books_created }} · 卷 {{ (result.outline as any).volumes }} · 分段 {{ (result.outline as any).arcs }} · 章纲 {{ (result.outline as any).chapters }}<template v-if="(result.outline as any).chapters_skipped">（已有跳过 {{ (result.outline as any).chapters_skipped }}）</template> · 伏笔 {{ (result.outline as any).foreshadows }} · 出场 {{ (result.outline as any).appearances }}<template v-if="(result.outline as any).bodies"> · 正文 {{ (result.outline as any).bodies }} 章</template><template v-if="(result.outline as any).bodies_skipped"> · {{ (result.outline as any).bodies_skipped }} 章正文没导入（加密世界的正文要在章节编辑页粘贴保存）</template></div>
      <div class="small muted">已在一个事务里写入，可在历史里查看和回滚。</div>
    </div>

    <template v-if="pv">
      <div class="row" style="margin: 12px 0 6px">
        <b>预览</b><span class="small muted">格式 {{ pv.format }} · {{ pv.summary.entities }} 个设定 · {{ pv.summary.relations }} 条关系（{{ pv.summary.relations_new }} 条可写入）<template v-if="pv.summary.unparsed"> · {{ pv.summary.unparsed }} 处没认出来</template></span>
        <span class="row" style="gap: 6px; margin-left: auto; order: 9">
          <button class="btn sm" @click="allSec(true)">全部展开</button>
          <button class="btn sm" @click="allSec(false)">全部折叠</button>
        </span>
        <span v-if="pv.summary.outline?.books" class="small muted">· 含大纲：{{ pv.summary.outline.books }} 本书、{{ pv.summary.outline.volumes }} 卷、{{ pv.summary.outline.arcs }} 个分段、{{ pv.summary.outline.chapters }} 章章纲、{{ pv.summary.outline.foreshadows }} 条伏笔</span>
      </div>
      <details class="imp-sec" :open="secOpen.items" @toggle="onSec('items', $event)">
        <summary>设定（{{ pv.summary.entities }} 个）</summary>
        <div v-if="shown.some(hasMore)" class="row small" style="float: right; gap: 6px">
            <button class="btn sm" @click="expandAll(true)">展开全部差异</button>
            <button class="btn sm" @click="expandAll(false)">收起全部</button>
          </div>
          <div class="tabs">
          <button v-for="k in tabs" :key="k" :class="{ on: tab === k }" @click="tab = k">{{ STATUS[k].name }} ({{ counts[k] ?? 0 }})</button>
        </div>
        <div class="row small" style="margin-bottom: 8px">
          批量：
          <button v-if="tab === 'new'" class="btn sm" @click="batch('new', 'create')">全部新建</button>
          <button v-if="tab === 'new'" class="btn sm" @click="batch('new', 'skip')">全部跳过</button>
          <button v-if="tab === 'duplicate'" class="btn sm" @click="batch('duplicate', 'create')">都当新设定新建</button>
          <button v-if="tab === 'duplicate'" class="btn sm" @click="batch('duplicate', 'skip')">全部跳过</button>
          <button v-if="tab === 'conflict' || tab === 'update'" class="btn sm" @click="batch(tab, 'merge')">全部合并</button>
          <button v-if="tab === 'conflict' || tab === 'update'" class="btn sm" @click="batch(tab, 'skip')">全部跳过</button>
          <button v-if="tab === 'unchanged' || tab === 'trashed'" class="btn sm" @click="batch(tab, 'skip')">全部跳过</button>
        </div>
        <p v-if="!shown.length" class="muted small">这一类没有条目。</p>
        <table v-else>
          <thead><tr><th>名称</th><th>类型</th><th>来源</th><th>说明</th><th>处理</th></tr></thead>
          <tbody>
            <template v-for="i in shown" :key="i.idx">
              <tr>
                <td><b>{{ i.name }}</b> <span :class="['pill', STATUS[i.status]?.cls]">{{ STATUS[i.status]?.name ?? i.status }}</span></td>
                <td>{{ i.type }}</td>
                <td class="small muted">{{ i.source?.file || i.group || '—' }}</td>
                <td class="small">
                  <span v-if="i.note" class="muted">{{ i.note }}</span>
                  <a v-else-if="i.diffs.length || i.similar.length" href="#" @click.prevent="toggle(i)">{{ open.has(i.idx) ? '收起' : i.diffs.length ? `${i.diffs.length} 处差异` : '相似设定' }}</a>
                  <span v-else class="muted">—</span>
                </td>
                <td>
                  <USelect size="sm" inline :value="act(i)" :aria-label="`处理 ${i.name}`" @change="setAct(i, ($event.target as HTMLSelectElement).value)">
                    <option v-for="(n, a) in ACT" :key="a" :value="a" :disabled="(a === 'merge' && !i.existing) || (a === 'create' && !!i.existing && i.status !== 'duplicate' && i.status !== 'new')">{{ n }}</option>
                  </USelect>
                </td>
              </tr>
              <tr v-if="open.has(i.idx)">
                <td colspan="5" style="background: var(--panel2)">
                  <div v-if="i.similar.length" class="small">疑似重复：<span v-for="s in i.similar" :key="s.id" class="pill p-warn" style="margin-right: 6px">{{ s.name }} · {{ s.score }}%</span></div>
                  <table v-if="i.diffs.length" class="small">
                    <thead><tr><th v-if="i.existing">合并</th><th>字段</th><th>现有（v{{ i.existing?.version }}）</th><th>文件里</th></tr></thead>
                    <tbody>
                      <tr v-for="d in i.diffs" :key="d.field">
                        <td v-if="i.existing"><input type="checkbox" :checked="fieldOn(i, d.field)" :disabled="act(i) !== 'merge'" :aria-label="`合并 ${d.field}`" @change="toggleField(i, d.field)" /></td>
                        <td><code>{{ d.field }}</code></td><td>{{ show(d.old) }}</td><td style="color: var(--brand)">{{ show(d.new) }}</td>
                      </tr>
                    </tbody>
                  </table>
                </td>
              </tr>
            </template>
          </tbody>
        </table>
      </details>

      <details v-if="pv.relations.length" class="imp-sec" :open="secOpen.rels" @toggle="onSec('rels', $event)">
        <summary>关系（{{ pv.relations.length }} 条，{{ pv.summary.relations_new }} 条新增）</summary>
        <table class="small">
          <tr v-for="(r, k) in pv.relations.slice(0, 100)" :key="k"><td>{{ r.src_name }}</td><td>{{ r.type }}</td><td>{{ r.dst_name }}</td><td>{{ r.book || '—' }}</td>
            <td><span :class="['pill', r.status === 'new' ? 'p-ok' : r.status === 'exists' ? 'p-info' : 'p-warn']">{{ r.status === 'new' ? '新增' : r.status === 'exists' ? '已存在' : '端点缺失，跳过' }}</span></td></tr>
        </table>
      </details>
      <details v-if="pv.unparsed.length" class="imp-sec" :open="secOpen.unparsed" @toggle="onSec('unparsed', $event)">
        <summary>没认出来的内容（{{ pv.unparsed.length }} 处，不会导入）</summary>
        <div v-for="(u, k) in pv.unparsed.slice(0, 50)" :key="k" class="small muted">{{ u.file }}<template v-if="u.line">:{{ u.line }}</template> {{ u.text || u.reason }}</div>
      </details>

      <div class="row" style="margin-top: 12px">
        <label class="small">出场写入到
          <USelect v-model="bookId" size="sm" inline><option value="">（不写出场）</option><option v-for="b in world.books" :key="b.id" :value="b.id">{{ b.name }}</option></USelect></label>
        <label class="small"><input v-model="withRel" type="checkbox" /> 同时导入关系</label>
        <span class="small muted">将新建 {{ tally.create }} · 合并 {{ tally.merge }} · 跳过 {{ tally.skip }}</span>
        <button class="btn pri" style="margin-left: auto" :disabled="busy || !canCommit" @click="confirm = true">确认导入</button>
      </div>
    </template>
    <ConfirmDialog v-model:show="confirm" title="确认导入？" :content="`将新建 ${tally.create} 个、合并 ${tally.merge} 个设定，跳过 ${tally.skip} 个。整批在一个事务里写入，出错会整体回滚，并记入历史。`" ok-text="导入" :loading="busy" @ok="commit" />
  </div>
</template>

<style scoped>
.imp-sec { margin-top: 10px; border: 1px solid var(--line); border-radius: 8px; padding: 0 12px; }
.imp-sec[open] { padding-bottom: 12px; }
.imp-sec > summary { cursor: pointer; padding: 10px 0; font-weight: 600; font-size: 13px; }
</style>
