<script setup lang="ts">
// 设定详情：概览 / 当前状态 / 经历 / 状态演化 / 关系 / 历史。对照 demo/app1.js showEnt()/stateAt()/evolution()/eventsOf()，
// app5.js newRelation/newEvent/newState/trashEntity，data_profiles.js 的人物档案字段（background/personality/motive/secret）。
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useMessage } from 'naive-ui'
import { api, ApiError, ConflictError } from '@/api/client'
import { useWorldStore } from '@/stores/world'
import { useCan } from '@/composables/useCan'
import InlineText from '@/components/ui/InlineText.vue'
import ConfirmDialog from '@/components/ConfirmDialog.vue'
import EmptyState from '@/components/EmptyState.vue'
import LoadingSkeleton from '@/components/LoadingSkeleton.vue'
import EntityFormModal, { type EntityRow } from '@/components/entity/EntityFormModal.vue'
import RelationFormModal from '@/components/entity/RelationFormModal.vue'
import EventFormModal from '@/components/entity/EventFormModal.vue'
import StateFormModal from '@/components/entity/StateFormModal.vue'
import { loadChapters } from '@/components/entity/chapters'
import { chapText, errText, inRange, useSchemaStore } from '@/components/entity/schemaStore'

interface StateRow { chapter_id: string; attrs: Record<string, unknown>; note: string | null; chapter_no: number; chapter_title: string; book_id: string; book_name: string }
interface EventRow { id: string; title: string; summary: string | null; role: string; chapter_no: number; book_id: string; book_name: string }
interface RelRow { id: string; type: string; book_id: string | null; chapters: (number | null)[] | null; years: number[] | null; version: number; direction: 'out' | 'in'; other_id: string; other_name: string; other_type: string }
interface Detail {
  entity: EntityRow & { updated_at: string }
  state: Record<string, unknown>
  state_at: { chapter_no: number } | null
  states: StateRow[]
  events: EventRow[]
  relations: RelRow[]
  appearances: { book_id: string; book_name: string; chapters: (number | null)[] | null; role_note: string | null }[]
}
interface Hist { id: number; op: string; before: Record<string, unknown> | null; after: Record<string, unknown> | null; at: string; actor_name: string | null; changed_fields: string[] | null }

const route = useRoute()
const router = useRouter()
const world = useWorldStore()
const { write: canWrite } = useCan()
const sch = useSchemaStore()
const msg = useMessage()
const w = computed(() => route.params.world as string)
const id = computed(() => route.params.id as string)

const TABS = ['概览', '当前状态', '经历', '状态演化', '关系', '历史'] as const
const tab = ref<(typeof TABS)[number]>('概览')
const d = ref<Detail | null>(null)
const sliced = ref<Detail | null>(null)
const hist = ref<Hist[]>([])
const maxCh = ref(100)
const ch = ref(1)
const loading = ref(true)
const err = ref('')
const showEdit = ref(false)
const showRel = ref(false)
const showEv = ref(false)
const showSt = ref(false)
const showDel = ref(false)
const busy = ref(false)

const e = computed(() => d.value?.entity)
const fields = computed(() => (e.value ? sch.fields(e.value.type) : []))
const attrRows = computed(() => {
  const a = e.value?.attrs ?? {}
  const known = fields.value.filter((f) => a[f.name] != null && a[f.name] !== '').map((f) => [f.name, a[f.name]] as const)
  const extra = Object.entries(a).filter(([k]) => !fields.value.some((f) => f.name === k))
  return [...known, ...extra]
})
const fmt = (v: unknown) => (Array.isArray(v) ? v.join('、') : typeof v === 'boolean' ? (v ? '是' : '否') : String(v ?? '—'))
const dead = (s: Record<string, unknown>) => s['存活'] === false || s['存活'] === 'false' || s['存活'] === '否' || /已故|已毁|已死/.test(String(s['状态'] ?? ''))

// ---- 状态演化：每个变化点一行，标出这一行改了哪些字段 ----
const evo = computed(() => {
  let acc: Record<string, unknown> = {}
  return (d.value?.states ?? []).map((s) => {
    const prev = acc
    acc = { ...acc, ...s.attrs }
    return { s, cum: acc, changed: Object.keys(s.attrs).filter((k) => prev[k] !== s.attrs[k]) }
  })
})
const evoKeys = computed(() => [...new Set(evo.value.flatMap((x) => Object.keys(x.cum)))])

// ---- 经历：事件 + 关系的开始/结束 + 生死（仅当前书） ----
const exps = computed(() => {
  const out: { no: number; text: string; src: '剧情' | '关系' | '生死'; sub?: string | null }[] = []
  for (const ev of d.value?.events ?? []) out.push({ no: ev.chapter_no, text: ev.title, src: '剧情', sub: ev.summary })
  for (const r of d.value?.relations ?? []) {
    if (r.book_id !== world.bookId || !r.chapters) continue
    if (r.chapters[0] != null) out.push({ no: r.chapters[0], text: `开始「${r.type}」关系：${r.other_name}`, src: '关系' })
    if (r.chapters[1] != null) out.push({ no: r.chapters[1] - 1, text: `结束「${r.type}」关系：${r.other_name}`, src: '关系' })
  }
  let was = false
  for (const s of evo.value) {
    const isDead = dead(s.cum)
    if (isDead && !was && s.s.book_id === world.bookId) out.push({ no: s.s.chapter_no, text: '死亡 / 损毁', src: '生死' })
    was = isDead
  }
  return out.sort((a, b) => a.no - b.no)
})

async function load() {
  loading.value = true
  err.value = ''
  try {
    await sch.load(w.value)
    const chs = await loadChapters(w.value, world.bookId)
    maxCh.value = Math.max(1, ...chs.map((c) => c.no))
    d.value = await api.get<Detail>(`/worlds/${w.value}/entities/${id.value}`, { query: { book: world.bookId ?? undefined } })
    if (!sliced.value || sliced.value.entity.id !== id.value) ch.value = Math.min(maxCh.value, d.value.states.length ? d.value.states[d.value.states.length - 1].chapter_no : maxCh.value)
    await loadSlice()
    await loadHist()
  } catch (x) {
    err.value = x instanceof ApiError && x.status === 404 ? '这个设定不存在或已被删除。' : (x as Error).message
  } finally {
    loading.value = false
  }
}
let st: number | undefined
async function loadSlice() {
  if (!world.bookId) return (sliced.value = d.value)
  sliced.value = await api.get<Detail>(`/worlds/${w.value}/entities/${id.value}`, { query: { book: world.bookId, chapter: ch.value } })
}
watch(ch, () => {
  window.clearTimeout(st)
  st = window.setTimeout(loadSlice, 150)
})
async function loadHist() {
  hist.value = await api.get<Hist[]>(`/worlds/${w.value}/history`, { query: { tbl: 'entity', row_id: id.value, limit: 50 }, quiet: true })
}
onMounted(load)
watch([id, () => world.bookId], load)

const slicedState = computed(() => sliced.value?.state ?? {})
const slicedRels = computed(() => sliced.value?.relations ?? [])
const slicedEvents = computed(() => (sliced.value?.events ?? []).filter((x) => x.book_id === world.bookId).slice(-3))
function jump(no: number) {
  ch.value = Math.min(Math.max(1, no), maxCh.value)
  tab.value = '当前状态'
}

// ---- 历史：字段级对比与回滚 ----
const SKIP = new Set(['version', 'updated_at', 'created_at', 'id', 'world_id', 'deleted_at'])
const diffOf = (h: Hist) => (h.changed_fields ?? []).filter((f) => !SKIP.has(f)).map((f) => ({ field: f, before: h.before?.[f], after: h.after?.[f] }))
const show = (v: unknown) => (v == null || v === '' ? '（空）' : typeof v === 'object' ? JSON.stringify(v, null, 0) : String(v))
const when = (s: string) => new Date(s).toLocaleString('zh-CN', { hour12: false })
async function revert(h: Hist, field: string) {
  if (!e.value) return
  try {
    await api.post(`/worlds/${w.value}/history/${h.id}/revert`, { fields: [field], version: e.value.version })
    msg.success(`已回滚字段「${field}」`)
    await load()
  } catch (x) {
    if (!(x instanceof ConflictError)) msg.error(errText(x))
    else if (x.choice === 'reload') await load()
  }
}

async function delRelation(r: RelRow) {
  try {
    await api.del(`/worlds/${w.value}/relations/${r.id}`, { version: r.version })
    msg.success('关系已删除')
    await load()
  } catch (x) {
    if (!(x instanceof ConflictError)) msg.error(errText(x))
  }
}
async function trash() {
  if (!e.value) return
  busy.value = true
  try {
    await api.del(`/worlds/${w.value}/entities/${e.value.id}`, { version: e.value.version })
    msg.success('已放进回收站')
    showDel.value = false
    await router.replace({ name: 'entities', params: { world: w.value } })
  } catch (x) {
    if (!(x instanceof ConflictError)) msg.error(errText(x))
  } finally {
    busy.value = false
  }
}
/** 长文本就地保存：PUT /entities/{id}，If-Match = 当前版本；只送改动的字段。 */
async function saveField(field: 'summary' | 'background' | 'motive' | 'secret', text: string) {
  if (!e.value) return
  const t = text.trim()
  const body: Record<string, unknown> =
    field === 'background' || field === 'motive' ? { profile: { ...(e.value.profile ?? {}), [field]: t || undefined } } : { [field]: t || null }
  await api.put(`/worlds/${w.value}/entities/${e.value.id}`, body, { version: e.value.version })
  msg.success('已保存（版本 +1，旧版本进历史）')
  await load()
}
// 返回上一页（从关系图、大纲等进来就回到那里）；直接打开链接、没有上一页时回设定库
const canBack = computed(() => !!(window.history.state as { back?: string } | null)?.back)
function goBack() {
  if (canBack.value) router.back()
  else router.push({ name: 'entities', params: { world: w.value }, query: { type: e.value?.type } })
}
const openEnt = (i: string) => router.push({ name: 'entity-detail', params: { world: w.value, id: i } })
</script>

<template>
  <LoadingSkeleton v-if="loading && !d" :rows="8" />
  <div v-else-if="err" class="banner err">{{ err }} <button class="btn sm" @click="router.push({ name: 'entities', params: { world: w } })">回设定库</button></div>
  <div v-else-if="d && e" class="card">
    <div class="row ed-head">
      <button class="btn sm" :title="canBack ? '返回上一页' : '回到设定库'" @click="goBack">← 返回</button>
      <h2 class="ed-name" style="margin: 0">{{ e.name }}</h2>
      <span class="tag" :style="{ background: sch.color(e.type), color: '#fff', margin: 0 }">{{ e.type }}</span>
      <span v-for="t in e.tags" :key="t" class="tag" style="margin: 0">{{ t }}</span>
      <span class="muted small ed-ver" style="margin-left: auto">版本 {{ e.version }} · {{ when(e.updated_at) }} 修改</span>
      <div v-if="canWrite" class="row ed-act" style="gap: 6px">
        <button class="btn sm" @click="showEdit = true">编辑</button>
        <button class="btn sm" @click="showEv = true">＋ 经历</button>
        <button class="btn sm" @click="showSt = true">＋ 状态变化</button>
        <button class="btn sm" @click="showRel = true">＋ 关系</button>
        <button class="btn sm" style="color: var(--err)" @click="showDel = true">删除</button>
      </div>
    </div>
    <InlineText style="margin-top: 10px" label="摘要" :model-value="e.summary" :can-edit="canWrite" :min-rows="6" :markdown="false" :save="(t) => saveField('summary', t)" @conflict="load" />
    <div class="tabs" role="tablist">
      <button v-for="t in TABS" :key="t" role="tab" :class="{ on: t === tab }" @click="tab = t">{{ t }}{{ t === '经历' ? ' ' + exps.length : t === '关系' ? ' ' + d.relations.length : '' }}</button>
    </div>

    <!-- 概览 -->
    <template v-if="tab === '概览'">
      <div class="kv">
        <template v-if="e.aliases.length"><div>别名</div><div>{{ e.aliases.join('、') }}</div></template>
        <template v-for="[k, v] in attrRows" :key="k"><div>{{ k }}</div><div>{{ fmt(v) }}</div></template>
        <template v-if="d.appearances.length">
          <div>出场书目</div>
          <div><div v-for="(a, i) in d.appearances" :key="i">《{{ a.book_name }}》{{ chapText(a.chapters) }}<span v-if="a.role_note" class="muted small"> · {{ a.role_note }}</span></div></div>
        </template>
      </div>
      <InlineText style="margin-top: 14px" label="背景" :model-value="e.profile?.background" :can-edit="canWrite" :save="(t) => saveField('background', t)" @conflict="load" />
      <template v-if="e.profile?.personality?.length"><h3>性格</h3><div><span v-for="x in e.profile.personality" :key="x" class="tag">{{ x }}</span></div></template>
      <InlineText v-if="e.type === '人物' || e.profile?.motive || canWrite" label="动机" :model-value="e.profile?.motive" :can-edit="canWrite" :save="(t) => saveField('motive', t)" @conflict="load" />
      <InlineText v-if="e.secret || canWrite" label="隐藏设定（剧透）" :model-value="e.secret" :can-edit="canWrite" :save="(t) => saveField('secret', t)" @conflict="load" />
      <p v-if="!e.profile?.background" class="muted small">这个设定还没有详细档案。「经历」「状态演化」可以在上方用「＋ 经历」「＋ 状态变化」补充。</p>
    </template>

    <!-- 当前状态 -->
    <template v-if="tab === '当前状态'">
      <div v-if="!world.bookId" class="banner">请先在顶栏选一本书，状态按书和章节切片。</div>
      <template v-else>
        <div class="row ed-ch" style="margin-bottom: 10px">
          查看《{{ world.book?.name }}》第 <input v-model.number="ch" type="range" min="1" :max="maxCh" class="ed-range" style="width: 300px" aria-label="章节" /> <b>{{ ch }}</b> 章时的状态
          <button class="btn sm" @click="router.push({ name: 'compare', params: { world: w }, query: { entity: e.id, a: `${world.bookId}:${Math.max(1, ch - 10)}`, b: `${world.bookId}:${ch}` } })">与前 10 章对比</button>
        </div>
        <div v-if="Object.keys(slicedState).length" class="kv"><template v-for="(v, k) in slicedState" :key="k"><div>{{ k }}</div><div>{{ fmt(v) }}</div></template></div>
        <p v-else class="muted">这一章时还没有记录状态（可能尚未出场）。</p>
        <h3 style="margin-top: 14px">这一章时有效的关系</h3>
        <div><span v-for="r in slicedRels" :key="r.id" class="tag" style="cursor: pointer" @click="openEnt(r.other_id)">{{ r.type }} · {{ r.other_name }}</span><span v-if="!slicedRels.length" class="muted small">无</span></div>
        <h3 style="margin-top: 14px">最近发生的事</h3>
        <div v-for="x in slicedEvents" :key="x.id" class="small">第 {{ x.chapter_no }} 章 · {{ x.title }}</div>
        <span v-if="!slicedEvents.length" class="muted small">无</span>
      </template>
    </template>

    <!-- 经历 -->
    <template v-if="tab === '经历'">
      <EmptyState v-if="!exps.length" title="还没有经历" hint="用「＋ 经历」记录发生在这个设定身上的事件。" />
      <table v-else>
        <tr><th style="width: 80px">章</th><th>事件</th><th style="width: 60px">来源</th></tr>
        <tr v-for="(x, i) in exps" :key="i" class="click" @click="jump(x.no)">
          <td>第 {{ x.no }} 章</td>
          <td>{{ x.text }}<div v-if="x.sub" class="muted small">{{ x.sub }}</div></td>
          <td><span class="pill" :class="x.src === '剧情' ? 'p-ok' : x.src === '生死' ? 'p-err' : 'p-info'">{{ x.src }}</span></td>
        </tr>
      </table>
      <div class="muted small" style="margin-top: 6px">点一行，跳到那一章时的状态。「关系」类由关系的章节区间生成，「生死」由状态里的存活 / 状态字段推出。</div>
    </template>

    <!-- 状态演化 -->
    <template v-if="tab === '状态演化'">
      <EmptyState v-if="!evo.length" title="还没有状态记录" hint="用「＋ 状态变化」记录从某一章起的境界、所在、身份等。" />
      <template v-else>
        <div class="tbl-wrap">
          <table>
            <tr><th>章</th><th v-for="k in evoKeys" :key="k">{{ k }}</th><th>说明</th></tr>
            <tr v-for="x in evo" :key="x.s.chapter_id" class="click" @click="jump(x.s.chapter_no)">
              <td>《{{ x.s.book_name }}》第 {{ x.s.chapter_no }} 章</td>
              <td v-for="k in evoKeys" :key="k" :style="x.changed.includes(k) ? 'background:var(--warnbg);font-weight:600' : 'color:var(--muted)'">{{ x.cum[k] == null ? '—' : fmt(x.cum[k]) }}</td>
              <td class="muted small">{{ x.s.note }}</td>
            </tr>
          </table>
        </div>
        <div class="muted small" style="margin-top: 6px">黄色 = 这一章变化的字段；灰色 = 沿用上一条。</div>
      </template>
    </template>

    <!-- 关系 -->
    <template v-if="tab === '关系'">
      <EmptyState v-if="!d.relations.length" title="还没有关系" hint="用「＋ 关系」建立与其他设定的关系。" />
      <table v-else>
        <tr><th>关系</th><th>对象</th><th>章节区间</th><th>第 {{ ch }} 章</th><th style="width: 40px" /></tr>
        <tr v-for="r in d.relations" :key="r.id" class="click" @click="openEnt(r.other_id)">
          <td><span class="dot" :style="{ background: sch.relColor(r.type) }" /> {{ sch.isSym(r.type) ? '↔' : r.direction === 'out' ? '→' : '←' }} {{ r.type }}</td>
          <td>{{ r.other_name }} <span class="muted small">{{ r.other_type }}</span></td>
          <td>{{ r.book_id ? chapText(r.chapters) : r.years ? `世界历 ${r.years[0] ?? ''}–${r.years[1] ?? '至今'}` : '全时间' }}</td>
          <td><span v-if="inRange(r.chapters, ch)" class="pill p-ok">有效</span><span v-else class="muted small">—</span></td>
          <td @click.stop><button v-if="canWrite" class="btn sm" title="删除这条关系" @click="delRelation(r)">×</button></td>
        </tr>
      </table>
      <button class="btn sm" style="margin-top: 8px" @click="router.push({ name: 'graph', params: { world: w }, query: { center: e.id } })">在关系图中以它为中心</button>
    </template>

    <!-- 历史 -->
    <template v-if="tab === '历史'">
      <EmptyState v-if="!hist.length" title="没有历史记录" />
      <div v-for="h in hist" :key="h.id" class="sug">
        <div class="small">
          <b>v{{ h.after?.version ?? '' }}</b> {{ when(h.at) }} · {{ h.actor_name ?? '系统' }} ·
          {{ h.op === 'I' ? '创建' : h.op === 'D' ? '删除' : '修改 ' + (diffOf(h).map((x) => x.field).join('、') || '（仅版本号）') }}
        </div>
        <table v-if="h.op === 'U' && diffOf(h).length" class="small" style="margin-top: 6px">
          <tr><th style="width: 90px">字段</th><th>修改前</th><th>修改后</th><th style="width: 80px" /></tr>
          <tr v-for="f in diffOf(h)" :key="f.field">
            <td>{{ f.field }}</td>
            <td style="word-break: break-all; color: var(--err)">{{ show(f.before) }}</td>
            <td style="word-break: break-all; color: var(--ok)">{{ show(f.after) }}</td>
            <td><button v-if="canWrite" class="btn sm" @click="revert(h, f.field)">回滚此字段</button></td>
          </tr>
        </table>
      </div>
      <div class="muted small">「回滚此字段」把该字段写回「修改前」的值（会产生一条新版本，不会丢历史）。</div>
    </template>

    <EntityFormModal v-model:show="showEdit" :world-id="w" :entity="e" @saved="load" />
    <RelationFormModal v-model:show="showRel" :world-id="w" :src="{ id: e.id, name: e.name }" :chapter="ch" @saved="load" />
    <EventFormModal v-model:show="showEv" :world-id="w" :entity="{ id: e.id, name: e.name }" :chapter="ch" @saved="load" />
    <StateFormModal v-model:show="showSt" :world-id="w" :entity="{ id: e.id, name: e.name }" :current="slicedState" :chapter="ch" @saved="load" />
    <ConfirmDialog v-model:show="showDel" title="放进回收站？" :content="`把「${e.name}」放进回收站？相关关系保留，30 天内可以在回收站恢复。`" ok-text="放进回收站" danger :loading="busy" @ok="trash" />
  </div>
</template>

<style scoped>
.ed-range { max-width: 100%; }
@media (max-width: 767px) {
  .ed-head { gap: 8px; }
  .ed-name { flex: 1 1 0; min-width: 0; overflow-wrap: anywhere; font-size: 20px; }
  .ed-ver { margin-left: 0 !important; flex: 1 1 100%; order: 9; }
  .ed-act { flex: 1 1 100%; order: 10; gap: 6px; }
  .ed-act .btn { flex: 1 1 auto; min-height: 38px; }
  .ed-ch { gap: 8px; }
  .ed-range { flex: 1 1 100%; width: 100% !important; }
}
</style>
