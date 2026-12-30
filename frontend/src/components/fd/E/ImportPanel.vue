<script setup lang="ts">
import USelect from '@/components/ui/USelect.vue'
// 导入：上传 → 预览（新增 / 疑似重复 / 字段冲突 …）→ 逐条或批量 create / merge / skip → 提交（一个事务写入，可回滚到历史）。
import { computed, ref } from 'vue'
import { useMessage } from 'naive-ui'
import { api } from '@/api/client'
import { useWorldStore } from '@/stores/world'
import { useCan } from '@/composables/useCan'
import ConfirmDialog from '@/components/ConfirmDialog.vue'
import { errText } from './util'

interface Diff { field: string; old: unknown; new: unknown }
interface Item {
  idx: number; type: string; name: string; id?: string | null; group?: string | null; source?: { file?: string } | null; status: string; action: string
  diffs: Diff[]; existing: { id: string; version: number; name: string } | null; similar: { id: string; name: string; score: number }[]; note?: string
}
interface Rel { id?: string; src_name: string; dst_name: string; type: string; book?: string; status: string }
interface Preview {
  summary: Record<string, number> & { outline?: Record<string, number> }; format: string; items: Item[]; relations: Rel[]; unparsed: { file?: string; line?: number; text?: string; reason?: string }[]
}
interface Job { id: string; status: string; error: string | null; params: Record<string, unknown> }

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

async function upload() {
  if (!file.value) return
  busy.value = true; err.value = ''; pv.value = null; result.value = null
  try {
    const fd = new FormData()
    fd.append('file', file.value)
    job.value = await api.post<Job>(`/worlds/${wid()}/import`, fd)
    const r = await api.get<{ job: Job; preview: Preview | null }>(`/worlds/${wid()}/import/${job.value.id}`, { query: { limit: 2000 } })
    pv.value = r.preview
    choice.value = {}; fields.value = {}; open.value = new Set()
    if (pv.value) tab.value = ['new', 'duplicate', 'conflict', 'update', 'unchanged', 'trashed'].find((k) => pv.value!.summary[k]) ?? 'new'
    else err.value = '文件已上传，但还在后台解析，稍后再来'
  } catch (e) {
    err.value = errText(e)
  } finally {
    busy.value = false
  }
}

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
    <div class="err-text">{{ err }}</div>

    <div v-if="result" class="card" style="margin-top: 10px; border-color: var(--ok)">
      导入完成：<template v-for="(v, k) in result" :key="k"><span v-if="typeof v === 'number'" class="pill p-ok" style="margin-right: 6px">{{ ({ created: '新建', merged: '合并', skipped: '跳过', relations: '关系' } as Record<string, string>)[k] ?? k }} {{ v }}</span></template>
      <div v-if="result.relations && typeof result.relations === 'object'" class="small" style="margin-top: 4px">关系：新建 {{ (result.relations as any).created }} · 跳过 {{ (result.relations as any).skipped }} · 对不上 {{ (result.relations as any).unresolved }}</div>
      <div v-if="result.outline" class="small" style="margin-top: 4px">大纲：新建书 {{ (result.outline as any).books_created }} · 卷 {{ (result.outline as any).volumes }} · 分段 {{ (result.outline as any).arcs }} · 章纲 {{ (result.outline as any).chapters }}<template v-if="(result.outline as any).chapters_skipped">（已有跳过 {{ (result.outline as any).chapters_skipped }}）</template> · 伏笔 {{ (result.outline as any).foreshadows }} · 出场 {{ (result.outline as any).appearances }}<template v-if="(result.outline as any).bodies"> · 正文 {{ (result.outline as any).bodies }} 章</template><template v-if="(result.outline as any).bodies_skipped"> · {{ (result.outline as any).bodies_skipped }} 章正文没导入（加密世界的正文要在章节编辑页粘贴保存）</template></div>
      <div class="small muted">已在一个事务里写入，可在历史里查看和回滚。</div>
    </div>

    <template v-if="pv">
      <div class="row" style="margin: 12px 0 6px">
        <b>预览</b><span class="small muted">格式 {{ pv.format }} · {{ pv.summary.entities }} 个设定 · {{ pv.summary.relations }} 条关系（{{ pv.summary.relations_new }} 条可写入）<template v-if="pv.summary.unparsed"> · {{ pv.summary.unparsed }} 处没认出来</template></span>
        <span v-if="pv.summary.outline?.books" class="small muted">· 含大纲：{{ pv.summary.outline.books }} 本书、{{ pv.summary.outline.volumes }} 卷、{{ pv.summary.outline.arcs }} 个分段、{{ pv.summary.outline.chapters }} 章章纲、{{ pv.summary.outline.foreshadows }} 条伏笔</span>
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

      <details v-if="pv.relations.length" style="margin-top: 10px">
        <summary class="small">关系（{{ pv.relations.length }} 条，{{ pv.summary.relations_new }} 条新增）</summary>
        <table class="small">
          <tr v-for="(r, k) in pv.relations.slice(0, 100)" :key="k"><td>{{ r.src_name }}</td><td>{{ r.type }}</td><td>{{ r.dst_name }}</td><td>{{ r.book || '—' }}</td>
            <td><span :class="['pill', r.status === 'new' ? 'p-ok' : r.status === 'exists' ? 'p-info' : 'p-warn']">{{ r.status === 'new' ? '新增' : r.status === 'exists' ? '已存在' : '端点缺失，跳过' }}</span></td></tr>
        </table>
      </details>
      <details v-if="pv.unparsed.length" style="margin-top: 6px">
        <summary class="small">没认出来的内容（{{ pv.unparsed.length }} 处，不会导入）</summary>
        <div v-for="(u, k) in pv.unparsed.slice(0, 50)" :key="k" class="small muted">{{ u.file }}<template v-if="u.line">:{{ u.line }}</template> {{ u.text || u.reason }}</div>
      </details>

      <div class="row" style="margin-top: 12px">
        <label class="small">出场写入到
          <USelect v-model="bookId" size="sm" inline><option value="">（不写出场）</option><option v-for="b in world.books" :key="b.id" :value="b.id">{{ b.name }}</option></USelect></label>
        <label class="small"><input v-model="withRel" type="checkbox" /> 同时导入关系</label>
        <span class="small muted">将新建 {{ tally.create }} · 合并 {{ tally.merge }} · 跳过 {{ tally.skip }}</span>
        <button class="btn pri" style="margin-left: auto" :disabled="busy || !(tally.create + tally.merge)" @click="confirm = true">确认导入</button>
      </div>
    </template>
    <ConfirmDialog v-model:show="confirm" title="确认导入？" :content="`将新建 ${tally.create} 个、合并 ${tally.merge} 个设定，跳过 ${tally.skip} 个。整批在一个事务里写入，出错会整体回滚，并记入历史。`" ok-text="导入" :loading="busy" @ok="commit" />
  </div>
</template>
