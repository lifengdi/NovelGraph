<script setup lang="ts">
import USelect from '@/components/ui/USelect.vue'
// 伏笔看板：待回收 / 超期 / 已回收；对照 demo/app3.js drawKanban()/showFs()、app5.js newForeshadow()。
// GET /worlds/{w}/foreshadows/board?book=&chapter=；拖到"已回收" = status paid，拖回"待回收" = status open（If-Match）；超期由 due_chapter < 当前章自动算。
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { useMessage } from 'naive-ui'
import { api, ConflictError } from '@/api/client'
import { useWorldStore } from '@/stores/world'
import EmptyState from '@/components/EmptyState.vue'
import LoadingSkeleton from '@/components/LoadingSkeleton.vue'
import ForeshadowDetailModal from '@/components/fb/ForeshadowDetailModal.vue'
import ForeshadowFormModal from '@/components/fb/ForeshadowFormModal.vue'
import { useViewport } from '@/composables/useViewport'
import { errText } from '@/components/fb/util'
import { fetchAllChaptersBrief } from '@/api/brief'
import type { Board, Fs, FsBrief } from '@/components/fb/fsTypes'

type Col = 'pending' | 'overdue' | 'paid'
const route = useRoute()
const world = useWorldStore()
const msg = useMessage()
const { isPhone } = useViewport()
const colSel = ref<Col>('pending') // 手机：一次只看一列
const w = computed(() => route.params.world as string)

const sel = ref(world.bookId ?? '') // '' = 全部书
const board = ref<Board | null>(null)
const cur = ref<number | string>('')
const loading = ref(true)
const error = ref('')
const showDropped = ref(false)
const volumes = ref<{ id: string; chapters: (number | null)[] }[]>([])
const chapterIds = ref<Record<number, string>>({})

const showDetail = ref(false)
const detailId = ref<string | null>(null)
const showForm = ref(false)
const editing = ref<Fs | null>(null)
const dragOver = ref<Col | null>(null)
let dragged: { f: FsBrief; from: Col } | null = null

const cols: { k: Col; name: string }[] = [
  { k: 'pending', name: '待回收' },
  { k: 'overdue', name: '超期未回收' },
  { k: 'paid', name: '已回收' },
]

async function load(chapter?: number) {
  loading.value = !board.value
  error.value = ''
  try {
    const q: Record<string, string | number> = { brief: 1 }
    if (sel.value) q.book = sel.value
    if (chapter) q.chapter = chapter
    board.value = await api.get<Board>(`/worlds/${w.value}/foreshadows/board`, { query: q })
    cur.value = board.value.current_chapter
  } catch (e) {
    error.value = errText(e)
  } finally {
    loading.value = false
  }
}
async function loadAux() {
  const b = sel.value || world.bookId
  if (!b) return
  try {
    volumes.value = await api.get<{ id: string; chapters: (number | null)[] }[]>(`/worlds/${w.value}/outline/volumes`, { query: { book: b }, quiet: true })
  } catch {
    /* 只影响"第几卷"和"跳到埋设章"，不阻断看板 */
  }
}
/** "跳到埋设章"才需要章号 → 章 id：打开详情时才取一次（摘要，按书缓存），看板本身不拉章节。 */
let idsFor = ''
async function ensureChapterIds() {
  const b = sel.value || world.bookId
  if (!b || idsFor === w.value + b) return
  try {
    const cs = await fetchAllChaptersBrief(w.value, b)
    chapterIds.value = Object.fromEntries(cs.map((c) => [c.no, c.id]))
    idsFor = w.value + b
  } catch {
    /* 只影响"跳到埋设章" */
  }
}
onMounted(async () => {
  await load()
  void loadAux()
  const o = route.query.open
  if (typeof o === 'string') openDetail(o)
})
watch(sel, () => {
  void load()
  void loadAux()
})
const onCur = () => {
  const n = Number(cur.value)
  if (Number.isInteger(n) && n >= 0) void load(n)
}
const currentNo = computed(() => board.value?.current_chapter ?? 0)

function openDetail(id: string) {
  detailId.value = id
  showDetail.value = true
  void ensureChapterIds()
}
function newFs() {
  editing.value = null
  showForm.value = true
}
function editFs(f: Fs) {
  showDetail.value = false
  editing.value = f
  showForm.value = true
}
async function afterConflict() {
  msg.warning('伏笔已被他人修改，已刷新')
  await load(Number(cur.value) || undefined)
}
const reload = () => load(Number(cur.value) || undefined)

// ---- 拖动 ----
function dragStart(e: DragEvent, f: FsBrief, from: Col) {
  dragged = { f, from }
  e.dataTransfer?.setData('text/plain', f.id)
  if (e.dataTransfer) e.dataTransfer.effectAllowed = 'move'
}
async function drop(to: Col) {
  dragOver.value = null
  const d = dragged
  dragged = null
  await move(d, to)
}
/** 拖动和手机上的按钮共用：把伏笔移到另一列 */
async function move(d: { f: FsBrief; from: Col } | null, to: Col) {
  if (!d || d.from === to) return
  if (!world.canWrite) return msg.warning('只读角色不能修改伏笔')
  if (to === 'overdue') return msg.warning('超期状态由章节自动判断，不能手动放入；延后计划回收章即可脱离超期')
  const status = to === 'paid' ? 'paid' : 'open'
  if (d.from === 'overdue' && status === 'open') return msg.info('这条伏笔已经是未回收状态，超期是因为计划回收章早于当前章；请编辑它的计划回收章')
  try {
    await api.put(`/worlds/${w.value}/foreshadows/${d.f.id}`, { status }, { version: d.f.version })
    msg.success(status === 'paid' ? `「${d.f.title}」已标记为已回收` : `「${d.f.title}」已改回待回收`)
  } catch (e) {
    if (e instanceof ConflictError) msg.warning('伏笔已被他人修改，已刷新')
    else msg.error('修改失败：' + errText(e))
  }
  await reload()
}
const overBy = (f: FsBrief) => (f.due_chapter != null ? currentNo.value - f.due_chapter : 0)
const total = computed(() => (board.value ? board.value.pending.length + board.value.overdue.length + board.value.paid.length + board.value.dropped.length : 0))
const impTag = (i: string | null) => (i === '核心' ? 'p-err' : i === '重要' ? 'p-warn' : 'p-info')
</script>

<template>
  <div>
    <div class="row fs-head" style="margin-bottom: 12px">
      <h2 style="margin: 0">伏笔看板</h2>
      <USelect v-model="sel" inline aria-label="选择书">
        <option value="">全部书</option>
        <option v-for="b in world.books" :key="b.id" :value="b.id">{{ b.name }}</option>
      </USelect>
      <label class="small muted">当前写到第 <input v-model="cur" class="input" type="number" min="0" style="width: 80px; display: inline-block" @change="onCur" /> 章</label>
      <span v-if="!isPhone" class="muted small">拖动卡片改状态：拖到「已回收」标记回收，拖回「待回收」撤销；超期由章节自动判断</span>
      <span v-else class="muted small">点卡片看详情；用卡片上的按钮标记回收；超期由章节自动判断</span>
      <button v-if="world.canWrite" class="btn sm pri" style="margin-left: auto" @click="newFs">＋ 新建伏笔</button>
    </div>

    <LoadingSkeleton v-if="loading" :rows="6" />
    <div v-else-if="error" class="banner err">加载失败：{{ error }} <button class="btn sm" @click="reload">重试</button></div>
    <template v-else-if="board">
      <EmptyState v-if="!total" title="还没有伏笔" hint="新建一条伏笔，记录埋设章和计划回收章">
        <button v-if="world.canWrite" class="btn pri" @click="newFs">＋ 新建伏笔</button>
      </EmptyState>
      <div v-if="total && isPhone" class="tabs fs-tabs">
        <button v-for="c in cols" :key="c.k" :class="{ on: colSel === c.k }" @click="colSel = c.k">{{ c.name }} <span class="muted">{{ board[c.k].length }}</span></button>
      </div>
      <div v-if="total" class="kanban">
        <div v-for="c in cols" v-show="!isPhone || colSel === c.k" :key="c.k" class="col" :class="{ drag: dragOver === c.k }" @dragover.prevent="dragOver = c.k" @dragleave="dragOver = null" @drop.prevent="drop(c.k)">
          <h3 v-if="!isPhone">{{ c.name }}<span class="muted">{{ board[c.k].length }}</span></h3>
          <div v-for="f in board[c.k]" :key="f.id" class="kc" :class="{ over: c.k === 'overdue' }" :draggable="world.canWrite" tabindex="0" @dragstart="dragStart($event, f, c.k)" @click="openDetail(f.id)" @keyup.enter="openDetail(f.id)">
            <div class="row" style="gap: 4px; flex-wrap: nowrap"><b style="flex: 1">{{ f.title }}</b><span v-if="f.importance && f.importance !== '一般'" class="pill" :class="impTag(f.importance)">{{ f.importance }}</span></div>
            <div class="muted small">埋：第 {{ f.plant_chapter ?? '—' }} 章 → 计划回收：第 {{ f.due_chapter ?? '—' }} 章</div>
            <div v-if="f.description_preview" class="small kc-desc">{{ f.description_preview }}</div>
            <div v-if="c.k === 'overdue'" class="small" style="color: var(--err)">已超期 {{ overBy(f) }} 章</div>
            <div v-if="f.category || f.entities.length" style="margin-top: 4px">
              <span v-if="f.category" class="tag">{{ f.category }}</span><span v-for="e in f.entities.slice(0, 3)" :key="e.id" class="tag">{{ e.name }}</span>
            </div>
            <div v-if="isPhone && world.canWrite && c.k !== 'overdue'" class="fs-ops" @click.stop>
              <button v-if="c.k === 'pending'" class="btn sm" @click="move({ f, from: c.k }, 'paid')">标为已回收</button>
              <button v-else class="btn sm" @click="move({ f, from: c.k }, 'pending')">改回待回收</button>
            </div>
            <div v-else-if="isPhone && world.canWrite && c.k === 'overdue'" class="fs-ops" @click.stop>
              <button class="btn sm" @click="move({ f, from: c.k }, 'paid')">标为已回收</button>
            </div>
          </div>
          <div v-if="!board[c.k].length" class="muted small" style="padding: 10px 0">（没有）</div>
        </div>
      </div>
      <div v-if="board.dropped.length" style="margin-top: 14px">
        <button class="btn sm" @click="showDropped = !showDropped">{{ showDropped ? '收起' : '展开' }}已放弃（{{ board.dropped.length }}）</button>
        <div v-if="showDropped" class="row" style="margin-top: 8px; align-items: stretch">
          <div v-for="f in board.dropped" :key="f.id" class="kc fs-dropped" style="cursor: pointer" @click="openDetail(f.id)"><b>{{ f.title }}</b><div class="muted small">埋：第 {{ f.plant_chapter ?? '—' }} 章 → 第 {{ f.due_chapter ?? '—' }} 章</div></div>
        </div>
      </div>
    </template>

    <ForeshadowDetailModal v-model:show="showDetail" :world-id="w" :fs-id="detailId" :current="currentNo" :can-write="world.canWrite" :volumes="volumes" :chapter-ids="chapterIds" @changed="reload" @edit="editFs" />
    <ForeshadowFormModal v-model:show="showForm" :world-id="w" :fs="editing" :book-id="sel || world.bookId" :current-chapter="currentNo" @saved="reload" @conflict="afterConflict" />
  </div>
</template>

<style scoped>
.kanban { display: grid; grid-template-columns: repeat(3, 1fr); gap: 14px; }
.col { background: var(--panel2); border: 1px solid var(--line); border-radius: 10px; padding: 10px; min-height: 300px; }
.col h3 { display: flex; justify-content: space-between; }
.kc { background: var(--panel); border: 1px solid var(--line); border-radius: 8px; padding: 8px 10px; margin-bottom: 8px; cursor: grab; }
.kc:hover, .kc:focus-visible { border-color: var(--brand); outline: none; }
.kc.over { border-color: var(--err); }
.col.drag { outline: 2px dashed var(--brand); }
@media (max-width: 1199px) { .kanban { grid-template-columns: repeat(3, minmax(240px, 1fr)); overflow-x: auto; scroll-snap-type: x proximity; padding-bottom: 6px; } .col { scroll-snap-align: start; } }
.fs-dropped { width: 260px; }
.fs-ops { margin-top: 8px; }
.kc-desc { margin-top: 4px; color: var(--text); opacity: .85; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; word-break: break-word; }
@media (max-width: 767px) {
  .kanban { display: block; overflow: visible; }
  .col { min-height: 0; padding: 8px; }
  .kc { padding: 12px; cursor: pointer; }
  .fs-ops .btn { width: 100%; }
  .fs-dropped { width: 100%; }
  .fs-head > .btn { margin-left: 0 !important; flex: 1 1 100%; }
}
</style>
