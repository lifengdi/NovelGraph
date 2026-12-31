<script setup lang="ts">
// 章节编辑右侧栏（对照 demo app5.js renderEdPanel / editChOutline）：本章 / 本卷 / 总纲 / 人物 / 伏笔，都能就地编辑。
import { computed, nextTick, reactive, ref, watch } from 'vue'
import { useMessage } from 'naive-ui'
import { api, ApiError } from '@/api/client'
import InlineText from '@/components/ui/InlineText.vue'
import OutlineEncNotice from '@/components/OutlineEncNotice.vue'
import EntityPicker from '@/components/EntityPicker.vue'
import { openSummary, b64d } from '@/crypto'
import type { Dek } from '@/crypto'
import type { Chapter } from './chapterIo'
import type { ChapterBrief } from '@/api/brief'
import { useOutlineExpand } from '@/composables/useOutlineExpand'

// 侧栏只要：本书总纲（GET /books/{id}）、卷（GET /outline/volumes，没有章节点）、分段名与范围（摘要大纲，缓存）、伏笔摘要。不拉全书章纲 / 伏笔说明全文。
interface Arc { id: string; name: string; chapters: [number, number | null] }
interface Vol { id: string; seq: number; name: string; range: [number, number | null]; map_note: string | null; realm_note: string | null; enemy_note: string | null; goal: string | null; hook: string | null; version: number; arcs: Arc[] }
interface VolRaw extends Omit<Vol, 'range' | 'arcs'> { chapters: [number, number | null] }
interface BookO { id: string; name: string; core: string | null; theme: string | null; main_line: string | null; sub_lines: { name: string; text: string }[]; writing_rules: string[]; version: number; volumes: Vol[] }
/** 伏笔摘要：没有 plant_note / payoff_note 全文（要看回收方案时再取单条） */
interface Fs { id: string; title: string; status: string; importance: string | null; plant_chapter: number | null; due_chapter: number | null; version: number; steps: { id: string; chapter_no: number; kind: string; note: string | null }[] }
// 分段名称与范围：后端没有单独的分段列表接口，只能从摘要大纲里取；打开「本卷」页签时才取一次，按书缓存 2 分钟（「本章」页签的分段名在取过之后才显示）
const arcCache = new Map<string, { at: number; arcs: Record<string, Arc[]> }>()
interface EvRow { id: string; title: string; summary: string | null; roles: { entity_id: string; name: string; role: string }[] }
interface Detail { entity: { id: string; name: string; type: string; summary: string | null; secret?: string | null }; state: Record<string, unknown>; relations: { id: string; type: string; direction: string; other_name: string }[]; appearances: unknown[] }

const props = defineProps<{
  worldId: string
  ch: Chapter
  canWrite: boolean
  mentionIds: string[]
  idName: Map<string, string>
  entType: Map<string, string>
  appearIds: string[]
  dekOf: (kv: number) => Dek | undefined
  worldKv: number
  tick: number // 外部通知刷新（保存后）
  siblings: ChapterBrief[] // 本书章节摘要（编辑器已取好），用来找上一章 / 下一章
}>()
const emit = defineEmits<{ meta: [Chapter]; 'open-entity': [string]; 'appearance-changed': [] }>()
const msg = useMessage()

const tab = ref<'本章' | '本卷' | '总纲' | '人物' | '伏笔'>('本章')
const book = ref<BookO | null>(null)
const events = ref<EvRow[]>([])
const fss = ref<Fs[]>([])
const loadErr = ref('')
const editing = ref<string | null>(null)
const busy = ref(false)

const vol = computed(() => book.value?.volumes.find((v) => props.ch.no >= v.range[0] && (v.range[1] == null || props.ch.no < v.range[1])) ?? null)
const arc = computed(() => vol.value?.arcs.find((a) => props.ch.no >= a.chapters[0] && (a.chapters[1] == null || props.ch.no < a.chapters[1])) ?? null)
const fsHere = computed(() => fss.value.filter((f) => f.plant_chapter === props.ch.no || f.due_chapter === props.ch.no || f.steps.some((s) => s.chapter_no === props.ch.no)))
const fsOpen = computed(() => fss.value.filter((f) => f.status === 'open' && (f.plant_chapter ?? 0) <= props.ch.no))
const fsRole = (f: Fs): [string, string] => {
  const s = f.steps.find((x) => x.chapter_no === props.ch.no)
  const k = s?.kind ?? (f.plant_chapter === props.ch.no ? 'plant' : f.due_chapter === props.ch.no ? 'payoff' : 'reinforce')
  return k === 'plant' ? ['p-info', '埋设'] : k === 'payoff' ? ['p-ok', '回收'] : ['p-warn', '强化']
}

async function loadAll() {
  loadErr.value = ''
  try {
    const [b, vs, ev, fs] = await Promise.all([
      api.get<Omit<BookO, 'volumes'>>(`/worlds/${props.worldId}/books/${props.ch.book_id}`, { quiet: true }),
      api.get<VolRaw[]>(`/worlds/${props.worldId}/outline/volumes`, { query: { book: props.ch.book_id }, quiet: true }),
      api.get<EvRow[]>(`/worlds/${props.worldId}/events`, { query: { chapter: props.ch.id }, quiet: true }),
      api.get<Fs[]>(`/worlds/${props.worldId}/foreshadows`, { query: { book: props.ch.book_id, brief: 1 }, quiet: true }),
    ])
    const cached = arcCache.get(props.ch.book_id)?.arcs ?? {}
    book.value = { ...b, volumes: vs.map(({ chapters, ...v }) => ({ ...v, range: chapters, arcs: cached[v.id] ?? [] })) }
    events.value = ev
    fss.value = fs
    if (tab.value === '本卷') void loadArcs()
  } catch (e) {
    loadErr.value = (e as Error).message
  }
}
watch(() => tab.value, (t) => t === '本卷' && void loadArcs())
/** 分段名称：摘要大纲里带着整本书的章节点（约 300KB），所以只在打开「本卷」页签时才取，且按书缓存。 */
async function loadArcs() {
  const bid = props.ch.book_id
  const hit = arcCache.get(bid)
  if (hit && Date.now() - hit.at < 120000) return
  try {
    const o = await api.get<{ volumes: { id: string; arcs: { id: string; name: string; chapters: [number, number | null] }[] }[] }[]>(`/worlds/${props.worldId}/outline`, { query: { book: bid, brief: 1 }, quiet: true })
    const arcs = Object.fromEntries((o[0]?.volumes ?? []).map((v) => [v.id, v.arcs.map((a) => ({ id: a.id, name: a.name, chapters: a.chapters }))]))
    arcCache.set(bid, { at: Date.now(), arcs })
    if (book.value && book.value.id === bid) book.value = { ...book.value, volumes: book.value.volumes.map((v) => ({ ...v, arcs: arcs[v.id] ?? [] })) }
  } catch {
    /* 分段只用于显示名称，取不到不影响编辑 */
  }
}
watch(() => [props.ch.id, props.tick], loadAll, { immediate: true })

const fail = (e: unknown) => msg.error(e instanceof ApiError ? e.message : (e as Error).message || '操作失败')

// ---- 本章 ----
const f1 = reactive({ title: '', outline: '', hook: '', req: '', target: '' as string | number, pov: null as string | null })
function editCh() {
  Object.assign(f1, { title: props.ch.title ?? '', outline: props.ch.outline ?? '', hook: props.ch.hook ?? '', req: (props.ch.requirements ?? []).join('\n'), target: props.ch.target_words ?? '', pov: props.ch.pov_entity })
  editing.value = 'ch'
}
async function saveCh() {
  busy.value = true
  try {
    const row = await api.put<Chapter>(`/worlds/${props.worldId}/chapters/${props.ch.id}`, {
      title: f1.title, outline: f1.outline, hook: f1.hook || null, requirements: f1.req.split('\n').map((x) => x.trim()).filter(Boolean),
      target_words: f1.target === '' ? null : Number(f1.target), pov_entity: f1.pov,
    }, { version: props.ch.version })
    emit('meta', row)
    editing.value = null
    msg.success('章纲已保存')
  } catch (e) {
    fail(e)
  } finally {
    busy.value = false
  }
}

/** 章节改名：就地编辑，沿用原接口与 If-Match，只替换 title。Enter 保存，Esc 取消。 */
const renaming = ref(false)
const titleDraft = ref('')
const titleInput = ref<HTMLInputElement | null>(null)
function startRename() {
  titleDraft.value = props.ch.title ?? ''
  renaming.value = true
  void nextTick(() => { titleInput.value?.focus(); titleInput.value?.select() })
}
watch(() => props.ch.id, () => (renaming.value = false))
async function saveTitle() {
  const c = props.ch
  const title = titleDraft.value.trim()
  if (title === (c.title ?? '')) return void (renaming.value = false)
  busy.value = true
  try {
    const row = await api.put<Chapter>(`/worlds/${props.worldId}/chapters/${c.id}`, {
      title, outline: c.outline ?? '', hook: c.hook || null, requirements: c.requirements ?? [],
      target_words: c.target_words ?? null, pov_entity: c.pov_entity,
    }, { version: c.version })
    emit('meta', row)
    renaming.value = false
    msg.success('章节名已保存')
  } catch (e) {
    fail(e)
  } finally {
    busy.value = false
  }
}

/** 就地保存章纲：沿用原接口与 If-Match，只替换 outline。 */
async function saveOutline(text: string) {
  const c = props.ch
  const row = await api.put<Chapter>(`/worlds/${props.worldId}/chapters/${c.id}`, {
    title: c.title ?? '', outline: text, hook: c.hook || null, requirements: c.requirements ?? [],
    target_words: c.target_words ?? null, pov_entity: c.pov_entity,
  }, { version: c.version })
  emit('meta', row)
  msg.success('章纲已保存')
}
/** 就地保存总纲里的长文本字段（核心 / 主线）。 */
async function saveBookField(field: 'core' | 'main_line', text: string) {
  const b = book.value!
  await api.put(`/worlds/${props.worldId}/books/${b.id}`, { core: b.core ?? '', theme: b.theme ?? '', main_line: b.main_line ?? '', sub_lines: b.sub_lines ?? [], writing_rules: b.writing_rules ?? [], [field]: text }, { version: b.version })
  await loadAll()
  msg.success('总纲已保存')
}

// ---- 本卷 ----
const f2 = reactive({ name: '', map_note: '', realm_note: '', enemy_note: '', goal: '', hook: '' })
function editVol() {
  const v = vol.value!
  Object.assign(f2, { name: v.name, map_note: v.map_note ?? '', realm_note: v.realm_note ?? '', enemy_note: v.enemy_note ?? '', goal: v.goal ?? '', hook: v.hook ?? '' })
  editing.value = 'vol'
}
async function saveVol() {
  busy.value = true
  try {
    await api.put(`/worlds/${props.worldId}/outline/volumes/${vol.value!.id}`, { ...f2 }, { version: vol.value!.version })
    editing.value = null
    await loadAll()
    msg.success('卷纲已保存')
  } catch (e) {
    fail(e)
  } finally {
    busy.value = false
  }
}
// 上一章 / 下一章的章纲：用编辑器已有的章节摘要（预览 120 字），要看全文点「展开」再取单章
const neighbors = computed(() => {
  const l = props.siblings
  return { prev: [...l].reverse().find((c) => c.no < props.ch.no) ?? null, next: l.find((c) => c.no > props.ch.no) ?? null }
})
const { expanded: nbOpen, busy: nbBusy, isCut: nbCut, toggle: nbToggle, outlineOf: nbOutline, clear: nbClear } = useOutlineExpand(() => props.worldId, (m) => msg.error(m))
watch(() => props.tick, nbClear)
// 伏笔「回收方案」：摘要里没有，点开才取单条
const payoff = ref<Record<string, string | null>>({})
async function showPayoff(f: Fs) {
  if (f.id in payoff.value) return void delete payoff.value[f.id]
  try {
    payoff.value = { ...payoff.value, [f.id]: (await api.get<{ payoff_note: string | null }>(`/worlds/${props.worldId}/foreshadows/${f.id}`, { quiet: true })).payoff_note ?? '（没有写回收方案）' }
  } catch (e) {
    fail(e)
  }
}

// ---- 总纲 ----
const f3 = reactive({ core: '', theme: '', main_line: '', sub: '', rules: '' })
function editBook() {
  const b = book.value!
  Object.assign(f3, { core: b.core ?? '', theme: b.theme ?? '', main_line: b.main_line ?? '', sub: (b.sub_lines ?? []).map((s) => `${s.name}：${s.text}`).join('\n'), rules: (b.writing_rules ?? []).join('\n') })
  editing.value = 'book'
}
async function saveBook() {
  busy.value = true
  try {
    const sub_lines = f3.sub.split('\n').map((x) => x.trim()).filter(Boolean).map((l) => {
      const i = l.search(/[：:]/)
      return i < 0 ? { name: l, text: '' } : { name: l.slice(0, i), text: l.slice(i + 1).trim() }
    })
    await api.put(`/worlds/${props.worldId}/books/${book.value!.id}`, { core: f3.core, theme: f3.theme, main_line: f3.main_line, sub_lines, writing_rules: f3.rules.split('\n').map((x) => x.trim()).filter(Boolean) }, { version: book.value!.version })
    editing.value = null
    await loadAll()
    msg.success('总纲已保存')
  } catch (e) {
    fail(e)
  } finally {
    busy.value = false
  }
}

// ---- 人物 ----
const pick = ref<string>('')
const pickOther = ref<string | null>(null)
const detail = ref<Detail | null>(null)
const stateText = ref('')
const ids = computed(() => props.mentionIds)
watch([ids, () => props.ch.id], () => {
  if (!pick.value || (!ids.value.includes(pick.value) && pick.value !== pickOther.value)) pick.value = ids.value[0] ?? ''
}, { immediate: true })
watch(pickOther, (v) => v && (pick.value = v))
async function loadDetail() {
  detail.value = null
  if (!pick.value) return
  try {
    detail.value = await api.get<Detail>(`/worlds/${props.worldId}/entities/${pick.value}`, { query: { book: props.ch.book_id, chapter: props.ch.no }, quiet: true })
  } catch (e) {
    fail(e)
  }
}
watch([pick, () => props.ch.id, () => props.tick], loadDetail, { immediate: true })
function editState() {
  stateText.value = Object.entries(detail.value?.state ?? {}).map(([k, v]) => `${k}=${typeof v === 'string' ? v : JSON.stringify(v)}`).join('\n')
  editing.value = 'state'
}
async function saveState() {
  busy.value = true
  try {
    const attrs: Record<string, unknown> = {}
    for (const l of stateText.value.split('\n')) {
      const i = l.indexOf('=')
      if (i <= 0) continue
      const v = l.slice(i + 1).trim()
      attrs[l.slice(0, i).trim()] = v === 'true' ? true : v === 'false' ? false : v
    }
    await api.put(`/worlds/${props.worldId}/states`, { entity_id: pick.value, chapter_id: props.ch.id, attrs })
    editing.value = null
    await loadDetail()
    msg.success(`已写入第 ${props.ch.no} 章的人物状态`)
  } catch (e) {
    fail(e)
  } finally {
    busy.value = false
  }
}

// ---- 伏笔 ----
async function setFs(f: Fs, status: 'open' | 'paid') {
  try {
    await api.put(`/worlds/${props.worldId}/foreshadows/${f.id}`, { status }, { version: f.version })
    await loadAll()
  } catch (e) {
    fail(e)
  }
}
async function addStep(f: Fs, kind: 'plant' | 'reinforce' | 'payoff') {
  try {
    await api.post(`/worlds/${props.worldId}/foreshadows/${f.id}/steps`, { chapter_no: props.ch.no, kind })
    await loadAll()
    msg.success(`已记为第 ${props.ch.no} 章${kind === 'plant' ? '埋设' : kind === 'payoff' ? '回收' : '强化'}`)
  } catch (e) {
    fail(e)
  }
}

// ---- 摘要（AI 同步产生的 summary 密文，chapter.summary AAD）----
const summary = ref('')
watch(() => [props.ch.id, props.ch.summary_cipher, props.tick], async () => {
  summary.value = ''
  if (!props.ch.summary_cipher) return
  const blob = b64d(props.ch.summary_cipher)
  for (const kv of new Set([props.worldKv, props.ch.key_version ?? 1, 1])) {
    const dek = props.dekOf(kv)
    if (!dek) continue
    try {
      summary.value = await openSummary(dek, blob, props.ch.id, kv)
      return
    } catch {
      /* 试下一个版本 */
    }
  }
}, { immediate: true })

const tc = (id: string) => `var(--c-${props.entType.get(id) ?? '人物'}, var(--brand))`
const tabs = computed<[string, string][]>(() => [['本章', '本章'], ['本卷', '本卷'], ['总纲', '总纲'], ['人物', `人物 ${ids.value.length}`], ['伏笔', `伏笔 ${fsOpen.value.length}`]])
</script>

<template>
  <div>
    <div class="tabs" style="flex-wrap: wrap">
      <button v-for="[k, label] in tabs" :key="k" :class="{ on: tab === k }" @click="tab = k as typeof tab; editing = null">{{ label }}</button>
    </div>
    <div v-if="loadErr" class="banner err small">{{ loadErr }}</div>

    <!-- 本章 -->
    <div v-if="tab === '本章'">
      <div class="ch-head" data-testid="side-ch-title">
        <template v-if="!renaming">
          <span class="ch-no">第 {{ ch.no }} 章</span>
          <b class="ch-name" :class="{ muted: !ch.title }" :title="ch.title ?? ''">{{ ch.title || '（未命名）' }}</b>
          <button v-if="canWrite" class="btn sm" data-testid="rename-ch-btn" @click="startRename">改名</button>
        </template>
        <form v-else class="ch-rename" @submit.prevent="saveTitle">
          <span class="ch-no">第 {{ ch.no }} 章</span>
          <input ref="titleInput" v-model="titleDraft" class="input" maxlength="200" placeholder="章节名" aria-label="章节名" :disabled="busy" @keydown.esc.prevent="renaming = false" />
          <button class="btn pri sm" :disabled="busy">保存</button>
          <button type="button" class="btn sm" :disabled="busy" @click="renaming = false">取消</button>
        </form>
      </div>
      <div class="small muted">{{ vol ? `第${vol.seq}卷《${vol.name}》` : '（本章不在任何卷里）' }}{{ arc ? ` · 第 ${arc.chapters[0]}–${arc.chapters[1] ?? '…'} 章「${arc.name}」` : '' }}</div>
      <template v-if="editing !== 'ch'">
        <InlineText label="章纲" :model-value="ch.outline" :can-edit="canWrite" :save="saveOutline" :markdown="false" style="margin-top: 8px" />
        <template v-if="ch.hook"><h3>章末钩子</h3><p class="small">{{ ch.hook }}</p></template>
        <template v-if="ch.requirements?.length"><h3>写作要求</h3><div class="small"><div v-for="(r, i) in ch.requirements" :key="i">· {{ r }}</div></div></template>
        <div class="kv small" style="margin-top: 6px">
          <div>视角</div><div>{{ ch.pov_entity ? idName.get(ch.pov_entity) ?? '…' : '—' }}</div>
          <div>目标字数</div><div>{{ ch.target_words ?? '—' }}<span v-if="ch.target_words" class="muted"> · 当前 {{ ch.word_count }}（{{ Math.round((ch.word_count / ch.target_words) * 100) }}%）</span></div>
        </div>
        <template v-if="summary"><h3 style="margin-top: 10px">本章摘要 <span class="pill p-info">AI</span></h3><p class="small" style="white-space: pre-wrap">{{ summary }}</p></template>
        <h3 style="margin-top: 10px">本章出场</h3>
        <span v-for="id in appearIds" :key="id" class="tag" :style="{ background: tc(id), color: '#fff', cursor: 'pointer' }" @click="emit('open-entity', id)">{{ idName.get(id) ?? id.slice(0, 6) }}</span>
        <span v-if="!appearIds.length" class="muted small">正文里用 @ 提及后显示，保存时自动记入出场</span>
        <h3 style="margin-top: 10px">本章事件</h3>
        <div v-for="e in events" :key="e.id" class="small">· {{ e.title }}<span v-if="e.roles.length" class="muted">（{{ e.roles.map((r) => r.name + '·' + r.role).join('、') }}）</span></div>
        <span v-if="!events.length" class="muted small">无</span>
        <h3 style="margin-top: 10px">本章伏笔</h3>
        <div v-for="f in fsHere" :key="f.id" class="small">· {{ f.title }} <span class="pill" :class="fsRole(f)[0]">{{ fsRole(f)[1] }}</span></div>
        <span v-if="!fsHere.length" class="muted small">无</span>
        <OutlineEncNotice />
        <div v-if="canWrite" class="row" style="margin-top: 10px"><button class="btn sm" @click="editCh">编辑章纲与设置</button></div>
      </template>
      <form v-else @submit.prevent="saveCh">
        <OutlineEncNotice />
        <label class="field"><span>标题</span><input v-model="f1.title" class="input" /></label>
        <label class="field"><span>本章事件（章纲）</span><textarea v-model="f1.outline" class="input" rows="6" /></label>
        <label class="field"><span>章末钩子</span><input v-model="f1.hook" class="input" /></label>
        <label class="field"><span>写作要求（每行一条）</span><textarea v-model="f1.req" class="input" rows="3" /></label>
        <label class="field"><span>视角人物</span><EntityPicker v-model="f1.pov" :world-id="worldId" type="人物" @pick="(h) => idName.set(h.id, h.name)" /></label>
        <label class="field"><span>目标字数</span><input v-model="f1.target" class="input" type="number" min="0" /></label>
        <div class="row"><button class="btn pri sm" :disabled="busy">保存</button><button type="button" class="btn sm" @click="editing = null">取消</button></div>
      </form>
    </div>

    <!-- 本卷 -->
    <div v-if="tab === '本卷'">
      <div v-if="!vol" class="muted small">第 {{ ch.no }} 章不在任何卷里。到「大纲」页建卷。</div>
      <template v-else-if="editing !== 'vol'">
        <h3>第{{ vol.seq }}卷 {{ vol.name }} <span class="muted small">第 {{ vol.range[0] }}–{{ vol.range[1] == null ? '…' : vol.range[1] - 1 }} 章</span></h3>
        <div class="kv small"><div>地图</div><div>{{ vol.map_note || '—' }}</div><div>境界</div><div>{{ vol.realm_note || '—' }}</div><div>本卷大敌</div><div>{{ vol.enemy_note || '—' }}</div><div>本卷目标</div><div>{{ vol.goal || '—' }}</div><div>卷末钩子</div><div>{{ vol.hook || '—' }}</div></div>
        <h3 style="margin-top: 10px">分段</h3>
        <div v-for="a in vol.arcs" :key="a.id" class="small" :style="a.chapters[0] <= ch.no && (a.chapters[1] == null || ch.no < a.chapters[1]) ? 'font-weight:700;color:var(--brand)' : ''">第 {{ a.chapters[0] }}–{{ a.chapters[1] == null ? '…' : a.chapters[1] - 1 }} 章 · {{ a.name }}<span v-if="a.chapters[0] <= ch.no && (a.chapters[1] == null || ch.no < a.chapters[1])"> ← 当前</span></div>
        <div v-if="!vol.arcs.length" class="muted small">还没有分段</div>
        <div v-if="vol.range[1] != null" class="small muted" style="margin-top: 4px">本卷进度：{{ Math.round(((ch.no - vol.range[0] + 1) / (vol.range[1] - vol.range[0])) * 100) }}%</div>
        <template v-if="neighbors.prev"><h3 style="margin-top: 10px">上一章纲（第 {{ neighbors.prev.no }} 章）</h3><p class="small" style="white-space: pre-wrap">{{ nbOutline(neighbors.prev) || '—' }}<template v-if="nbCut(neighbors.prev) && !nbOpen.has(neighbors.prev.id)">…</template> <a v-if="nbCut(neighbors.prev)" href="#" @click.prevent="nbToggle(neighbors.prev)">{{ nbBusy.has(neighbors.prev.id) ? '加载中…' : nbOpen.has(neighbors.prev.id) ? '收起' : '展开全文' }}</a></p></template>
        <template v-if="neighbors.next"><h3>下一章纲（第 {{ neighbors.next.no }} 章）</h3><p class="small" style="white-space: pre-wrap">{{ nbOutline(neighbors.next) || '—' }}<template v-if="nbCut(neighbors.next) && !nbOpen.has(neighbors.next.id)">…</template> <a v-if="nbCut(neighbors.next)" href="#" @click.prevent="nbToggle(neighbors.next)">{{ nbBusy.has(neighbors.next.id) ? '加载中…' : nbOpen.has(neighbors.next.id) ? '收起' : '展开全文' }}</a></p></template>
        <div v-if="canWrite" class="row" style="margin-top: 10px"><button class="btn sm" @click="editVol">编辑本卷</button></div>
      </template>
      <form v-else @submit.prevent="saveVol">
        <label class="field"><span>卷名</span><input v-model="f2.name" class="input" /></label>
        <label class="field"><span>地图</span><input v-model="f2.map_note" class="input" /></label>
        <label class="field"><span>境界</span><input v-model="f2.realm_note" class="input" /></label>
        <label class="field"><span>本卷大敌</span><input v-model="f2.enemy_note" class="input" /></label>
        <label class="field"><span>本卷目标</span><input v-model="f2.goal" class="input" /></label>
        <label class="field"><span>卷末钩子</span><input v-model="f2.hook" class="input" /></label>
        <div class="row"><button class="btn pri sm" :disabled="busy">保存</button><button type="button" class="btn sm" @click="editing = null">取消</button></div>
      </form>
    </div>

    <!-- 总纲 -->
    <div v-if="tab === '总纲'">
      <div v-if="!book" class="muted small">没有读到本书的大纲。</div>
      <template v-else-if="editing !== 'book'">
        <InlineText label="一句话核心" :model-value="book.core" :can-edit="canWrite" :min-rows="3" :save="(t) => saveBookField('core', t)" :markdown="false" />
        <h3>主题</h3><p class="small">{{ book.theme || '—' }}</p>
        <InlineText label="主线" :model-value="book.main_line" :can-edit="canWrite" :save="(t) => saveBookField('main_line', t)" />
        <h3>副线</h3>
        <div v-for="(s, i) in book.sub_lines" :key="i" class="small"><b>{{ s.name }}</b>：{{ s.text }}</div>
        <span v-if="!book.sub_lines?.length" class="muted small">无</span>
        <h3 style="margin-top: 10px">分卷</h3>
        <table class="small"><tr v-for="v in book.volumes" :key="v.id" :style="v.id === vol?.id ? 'background:var(--brand2);font-weight:600' : ''"><td>{{ v.seq }}</td><td>{{ v.name }}</td><td>{{ v.range[0] }}–{{ v.range[1] == null ? '…' : v.range[1] - 1 }}</td><td>{{ v.realm_note }}</td></tr></table>
        <h3 style="margin-top: 10px">写作总规则</h3>
        <div v-for="(r, i) in book.writing_rules" :key="i" class="small">· {{ r }}</div>
        <span v-if="!book.writing_rules?.length" class="muted small">无</span>
        <div v-if="canWrite" class="row" style="margin-top: 10px"><button class="btn sm" @click="editBook">编辑总纲</button></div>
      </template>
      <form v-else @submit.prevent="saveBook">
        <label class="field"><span>一句话核心</span><textarea v-model="f3.core" class="input" rows="2" /></label>
        <label class="field"><span>主题</span><input v-model="f3.theme" class="input" /></label>
        <label class="field"><span>主线</span><textarea v-model="f3.main_line" class="input" rows="3" /></label>
        <label class="field"><span>副线（每行「名称：内容」）</span><textarea v-model="f3.sub" class="input" rows="3" /></label>
        <label class="field"><span>写作总规则（每行一条）</span><textarea v-model="f3.rules" class="input" rows="3" /></label>
        <div class="row"><button class="btn pri sm" :disabled="busy">保存</button><button type="button" class="btn sm" @click="editing = null">取消</button></div>
      </form>
    </div>

    <!-- 人物 -->
    <div v-if="tab === '人物'">
      <div style="margin-bottom: 8px">
        <span v-for="id in ids" :key="id" class="tag" :style="{ background: tc(id), color: '#fff', cursor: 'pointer', outline: id === pick ? '2px solid var(--brand)' : 'none' }" @click="pick = id; editing = null">{{ idName.get(id) ?? id.slice(0, 6) }}</span>
      </div>
      <div style="margin-bottom: 8px"><EntityPicker v-model="pickOther" :world-id="worldId" placeholder="查看其他设定…" @pick="(h) => { idName.set(h.id, h.name); pickOther = null; pick = h.id }" /></div>
      <div v-if="!pick" class="muted small">本章还没有 @ 提及任何设定。</div>
      <template v-else-if="detail">
        <h3>{{ detail.entity.name }} <span class="muted small">{{ detail.entity.type }}</span></h3>
        <p class="small">{{ detail.entity.summary }}</p>
        <h3>第 {{ ch.no }} 章时的状态</h3>
        <template v-if="editing !== 'state'">
          <div v-if="Object.keys(detail.state).length" class="kv small"><template v-for="(v, k) in detail.state" :key="k"><div>{{ k }}</div><div>{{ typeof v === 'string' ? v : JSON.stringify(v) }}</div></template></div>
          <span v-else class="muted small">这一章还没有状态记录</span>
          <div v-if="canWrite" class="row" style="margin-top: 6px"><button class="btn sm" @click="editState">编辑本章状态</button></div>
        </template>
        <form v-else @submit.prevent="saveState">
          <textarea v-model="stateText" class="input" rows="5" placeholder="每行一项：键=值，例如 境界=炼气二层" />
          <div class="row" style="margin-top: 6px"><button class="btn pri sm" :disabled="busy">保存</button><button type="button" class="btn sm" @click="editing = null">取消</button></div>
        </form>
        <h3 style="margin-top: 8px">此时的关系</h3>
        <span v-for="r in detail.relations" :key="r.id" class="tag">{{ r.type }} · {{ r.other_name }}</span>
        <span v-if="!detail.relations.length" class="muted small">无</span>
        <template v-if="detail.entity.secret"><OutlineEncNotice /><h3 style="margin-top: 8px">隐藏设定 <span class="pill p-warn">剧透</span></h3><details class="small"><summary>点开查看</summary>{{ detail.entity.secret }}</details></template>
        <div class="row" style="margin-top: 10px"><button class="btn sm" @click="emit('open-entity', pick)">打开完整设定</button></div>
      </template>
      <div v-else class="muted small">加载中…</div>
    </div>

    <!-- 伏笔 -->
    <div v-if="tab === '伏笔'">
      <div class="small muted" style="margin-bottom: 6px">第 {{ ch.no }} 章时已埋下、还没回收的伏笔</div>
      <div v-for="f in fsOpen" :key="f.id" class="sug">
        <b>{{ f.title }}</b> <span v-if="f.importance" class="tag">{{ f.importance }}</span>
        <div class="small muted">埋于第 {{ f.plant_chapter ?? '?' }} 章 · 计划第 {{ f.due_chapter ?? '?' }} 章回收<template v-if="f.due_chapter != null"> · <span class="pill" :class="f.due_chapter - ch.no < 0 ? 'p-err' : f.due_chapter - ch.no <= 20 ? 'p-warn' : 'p-info'">{{ f.due_chapter - ch.no < 0 ? `超期 ${ch.no - f.due_chapter} 章` : `还剩 ${f.due_chapter - ch.no} 章` }}</span></template></div>
        <div v-if="f.id in payoff" class="small">回收：{{ payoff[f.id] }}</div>
        <a href="#" class="small" @click.prevent="showPayoff(f)">{{ f.id in payoff ? '收起回收方案' : '看回收方案' }}</a>
        <div v-if="canWrite" class="row" style="margin-top: 4px"><button class="btn sm" @click="addStep(f, 'reinforce')">本章强化</button><button class="btn sm" @click="addStep(f, 'payoff')">本章回收</button><button class="btn sm" @click="setFs(f, 'paid')">标记已回收</button></div>
      </div>
      <span v-if="!fsOpen.length" class="muted small">无</span>
    </div>
  </div>
</template>

<style scoped>
.ch-head { display: flex; align-items: center; gap: 8px; margin-bottom: 6px; min-width: 0; }
.ch-head .ch-no { flex: none; color: var(--muted); font-size: 13px; }
.ch-head .ch-name { flex: 1; min-width: 0; font-size: 16px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.ch-rename { display: flex; align-items: center; gap: 6px; flex: 1; min-width: 0; }
.ch-rename .input { flex: 1; min-width: 0; }
</style>
