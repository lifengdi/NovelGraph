<script setup lang="ts">
// 世界首页：对照 demo index.html #p-home、app1.js stats/recent/todo、app9.js notices。
import { computed, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { useMessage } from 'naive-ui'
import { api } from '@/api/client'
import { useWorldStore } from '@/stores/world'
import EmptyState from '@/components/EmptyState.vue'
import LoadingSkeleton from '@/components/LoadingSkeleton.vue'
import ConfirmDialog from '@/components/ConfirmDialog.vue'
import NewBookModal from '@/components/NewBookModal.vue'
import { useCan } from '@/composables/useCan'
import { useColumnWidths, type ResizableCol } from '@/composables/useColumnWidths'
import type { Book } from '@/api/types'

interface Dash {
  world: { id: string; name: string; description: string | null; genre: string | null; key_version: number; encrypt_body: boolean }
  role: string
  books: { id: string; name: string; seq: number; summary: string | null; n_chapters: number; words: number; last_edited: string | null }[]
  stats: { entities_by_type: Record<string, number>; entities: number; relations: number; chapters: number; words: number; books: number }
  recent: { id: number; tbl: string; row_id: string; op: string; at: string; actor_name: string | null; label: string | null }[]
  open_violations: number
  pending_suggestions: number
  foreshadows: { open: number; paid: number }
  queued_tasks: number
  sync_batches: Batch[]
}
interface Batch { id: string; created_at: string; n_changes: number; mode?: string; created_by_name?: string | null; undone_at?: string | null; chapter_id?: string | null }

const world = useWorldStore()
const router = useRouter()
const d = ref<Dash | null>(null)
const err = ref('')
const loading = ref(true)
const guideOff = ref(false)

const wid = computed(() => world.current?.id ?? '')
async function load() {
  if (!wid.value) return
  loading.value = true
  err.value = ''
  guideOff.value = localStorage.getItem('ng_guide_off_' + wid.value) === '1'
  try {
    d.value = await api.get<Dash>(`/worlds/${wid.value}/dashboard`)
  } catch (e) {
    err.value = (e as Error).message
  } finally {
    loading.value = false
  }
}
onMounted(load)
watch(wid, load)

const TYPE_COLOR: Record<string, string> = { 人物: 'var(--c-人物)', 地点: 'var(--c-地点)', 势力: 'var(--c-势力)', 功法: 'var(--c-功法)', 法宝: 'var(--c-法宝)', 事件: 'var(--c-事件)' }
const stats = computed(() => {
  if (!d.value) return []
  const s = d.value.stats
  const bt = Object.entries(s.entities_by_type)
  const top = bt.slice(0, 4).map(([k, v]) => `${k} ${v}`).join(' · ')
  return [
    { l: '设定', n: s.entities, sub: top || '还没有设定' },
    { l: '关系', n: s.relations, sub: '带章节区间' },
    { l: '章节', n: s.chapters, sub: `${s.books} 本书 · 共 ${s.words >= 10000 ? (s.words / 10000).toFixed(1) + ' 万' : s.words} 字` },
    { l: '伏笔', n: d.value.foreshadows.open + ' 待回收', sub: `已回收 ${d.value.foreshadows.paid}` },
  ]
})
const OPS: Record<string, string> = { I: '新建', U: '修改', D: '删除', insert: '新建', update: '修改', delete: '删除' }
const TBLS: Record<string, string> = { entity: '设定', chapter: '章节', book: '书', relation: '关系', foreshadow: '伏笔', event: '事件', map_layer: '地图', map_feature: '地图要素', sync_batch: '同步批次', rule: '规则', world_member: '成员', entity_state: '人物状态', outline_volume: '大纲·卷', outline_arc: '大纲·段' }
const when = (s: string) => {
  const t = new Date(s)
  const same = t.toDateString() === new Date().toDateString()
  return same ? t.toTimeString().slice(0, 5) : `${t.getMonth() + 1}-${t.getDate()} ${t.toTimeString().slice(0, 5)}`
}
const go = (name: string, params: Record<string, string> = {}) => router.push({ name, params: { world: wid.value, ...params } })
function openRecent(r: Dash['recent'][number]) {
  if (r.tbl === 'entity') void go('entity-detail', { id: r.row_id })
  else if (r.tbl === 'chapter') void go('chapter-editor', { id: r.row_id }).catch(() => go('chapters'))
  else if (r.tbl.startsWith('map')) void go('map')
}

// 新世界首次进入的 5 步引导（做完自动打勾）
const steps = computed(() => {
  const s = d.value?.stats
  if (!s) return []
  return [
    { t: '新建一本书', hint: '顶部「＋ 新建 → 书」', done: s.books > 0, to: 'chapters' },
    { t: '建立设定', hint: '人物、地点、势力…可以手动建，也可以让 AI 从正文抽取', done: s.entities > 0, to: 'entities' },
    { t: '写第一章', hint: '正文在浏览器里加密保存', done: s.chapters > 0, to: 'chapters' },
    { t: '连接本地 AI 设备', hint: '生成设备令牌，在自己的电脑上运行 Worker', done: false, to: 'ai-settings' },
    { t: '跑一次一致性检查', hint: '发现死人复活、境界倒退等问题', done: false, to: 'rules' },
  ]
})
const showGuide = computed(() => !guideOff.value && d.value && (d.value.stats.entities === 0 || d.value.stats.chapters === 0))
function dismissGuide() {
  guideOff.value = true
  localStorage.setItem('ng_guide_off_' + wid.value, '1')
}
// ---- 书目：列宽可拖动（记在本机），简介只显示开头一段，点「展开」看全文；可编辑、删除 ----
const { write: canWrite } = useCan()
const msg = useMessage()
const SUMMARY_MAX = 60
const bookCols = computed<ResizableCol[]>(() => [
  { key: 'seq', name: '#', w: 56 }, { key: 'name', name: '书名', w: 200 }, { key: 'n', name: '章节', w: 72 },
  { key: 'words', name: '字数', w: 96 }, { key: 'edited', name: '最近编辑', w: 120 }, { key: 'summary', name: '简介', w: 360 },
  ...(canWrite.value ? [{ key: 'act', name: '操作', w: 120 }] : []),
])
const bw = useColumnWidths(bookCols, () => 'ng_home_book_cols', 'summary', 'bookTable')
const openSummary = ref(new Set<string>())
const cut = (s: string | null) => !!s && s.length > SUMMARY_MAX
const shortSummary = (b: Dash['books'][number]) => (b.summary && !openSummary.value.has(b.id) && cut(b.summary) ? b.summary.slice(0, SUMMARY_MAX).trimEnd() + '…' : b.summary)
function toggleSummary(id: string) {
  const s = new Set(openSummary.value)
  if (s.has(id)) s.delete(id)
  else s.add(id)
  openSummary.value = s
}
const fmtWords = (n: number) => (n >= 10000 ? (n / 10000).toFixed(1) + ' 万' : String(n))

const editing = ref<Book | null>(null)
const showEdit = computed({ get: () => !!editing.value, set: (v) => { if (!v) editing.value = null } })
function editBook(id: string) {
  const b = world.books.find((x) => x.id === id)
  if (b) editing.value = b
  else msg.warning('书单已变化，请刷新后再试')
}
const delTarget = ref<Dash['books'][number] | null>(null)
const delName = ref('')
const delBusy = ref(false)
const showDel = computed({ get: () => !!delTarget.value, set: (v) => { if (!v) delTarget.value = null } })
function askDelete(b: Dash['books'][number]) {
  delName.value = ''
  delTarget.value = b
}
async function doDelete() {
  const b = delTarget.value
  if (!b) return
  delBusy.value = true
  try {
    const r = await world.deleteBook(b.id)
    msg.success(r.chapters ? `已删除《${b.name}》，${r.chapters} 章一起放进了回收站` : `已删除《${b.name}》`)
    delTarget.value = null
    await load()
  } catch (e) {
    msg.error((e as Error).message || '删除失败')
  } finally {
    delBusy.value = false
  }
}

const keyText = computed(
  () => ({ ready: '已解锁，可读写正文', plain: '本世界未开启正文加密', locked: '加密口令未解锁', waiting_owner: '等待所有者授权正文', loading: '正在取世界密钥…', verify_owner: '等待核对所有者安全码', owner_changed: '所有者安全码变化，已拦截', error: '密钥处理失败', idle: '' })[world.keyState],
)
</script>

<template>
  <div v-if="world.current">
    <h2>{{ world.current.name }}<span v-if="world.book"> · 《{{ world.book.name }}》</span></h2>
    <LoadingSkeleton v-if="loading && !d" />
    <div v-else-if="err" class="banner err">加载失败：{{ err }} <button class="btn sm" @click="load">重试</button></div>
    <template v-else-if="d">
      <div v-if="showGuide" class="card" style="margin-bottom: 14px; border-color: var(--brand)" data-test="guide">
        <div class="row"><h3 style="margin: 0">开始使用 · 5 步</h3><span class="muted small">{{ steps.filter((s) => s.done).length }} / 5 已完成</span>
          <button class="btn sm" style="margin-left: auto" @click="dismissGuide">不再显示</button></div>
        <div class="grid guide-grid" style="margin-top: 10px">
          <div v-for="(s, i) in steps" :key="i" class="sug" style="margin: 0; cursor: pointer" :style="s.done ? 'opacity:.6' : ''" @click="go(s.to)">
            <div><span class="pill" :class="s.done ? 'p-ok' : 'p-info'">{{ s.done ? '✓' : i + 1 }}</span> <b>{{ s.t }}</b></div>
            <div class="small muted" style="margin-top: 4px">{{ s.hint }}</div>
          </div>
        </div>
      </div>

      <div class="grid g4">
        <div v-for="s in stats" :key="s.l" class="card stat"><div class="l">{{ s.l }}</div><div class="n">{{ s.n }}</div><div class="muted small">{{ s.sub }}</div></div>
      </div>
      <div v-if="d.world.encrypt_body" class="muted small" style="margin-top: 8px">🔒 正文端到端加密 · 密钥版本 v{{ d.world.key_version }}</div>
      <div v-if="keyText && world.keyState !== 'ready' && world.keyState !== 'plain'" class="banner" style="margin-top: 12px">正文密钥：{{ keyText }}</div>

      <div class="grid g2" style="margin-top: 14px">
        <div class="card">
          <h3>最近修改</h3>
          <EmptyState v-if="!d.recent.length" title="还没有修改记录" />
          <div v-else class="tbl-wrap"><table>
            <tr><th>时间</th><th>对象</th><th>操作</th><th>谁</th></tr>
            <tr v-for="r in d.recent.slice(0, 8)" :key="r.id" class="click" @click="openRecent(r)">
              <td class="small">{{ when(r.at) }}</td>
              <td>{{ r.label || '（' + (TBLS[r.tbl] ?? r.tbl) + '）' }} <span class="muted small">{{ TBLS[r.tbl] ?? r.tbl }}</span></td>
              <td>{{ OPS[r.op] ?? r.op }}</td>
              <td class="small">{{ r.actor_name ?? '系统' }}</td>
            </tr>
          </table></div>
        </div>
        <div class="card">
          <h3>待处理</h3>
          <p>
            <span class="pill" :class="d.open_violations ? 'p-err' : 'p-ok'">{{ d.open_violations }}</span> 条一致性问题
            <a href="#" @click.prevent="go('rules')">去处理</a>
          </p>
          <p>
            <span class="pill" :class="d.pending_suggestions ? 'p-info' : 'p-ok'">{{ d.pending_suggestions }}</span> 条 AI 建议待审核
            <a href="#" @click.prevent="go('ai')">去审核</a>
          </p>
          <p class="muted small">本地 Worker 队列：{{ d.queued_tasks ? `${d.queued_tasks} 个任务排队或运行中` : '没有排队的任务' }}
            <a href="#" @click.prevent="go('ai-settings')">查看</a></p>
          <h3 style="margin-top: 14px">同步变更</h3>
          <div v-if="!d.sync_batches.length" class="muted small">还没有章节同步记录。</div>
          <table v-else>
            <tr v-for="b in d.sync_batches" :key="b.id">
              <td class="small">{{ when(b.created_at) }}</td>
              <td>{{ b.n_changes }} 条变更</td>
              <td class="small muted">{{ b.created_by_name ?? '自动' }}</td>
              <td><span v-if="b.undone_at" class="pill">已撤销</span></td>
            </tr>
          </table>
        </div>
      </div>

      <div class="card" style="margin-top: 14px">
        <h3>书目</h3>
        <EmptyState v-if="!d.books.length" title="还没有书" hint="用顶部「＋ 新建 → 书」创建。" />
        <template v-else>
          <div class="row muted small" style="margin: -4px 0 6px">点一行设为当前书；拖表头右边缘可调列宽，双击恢复<button v-if="bw.customized.value" class="btn sm" style="margin-left: auto" @click="bw.resetWidths">重置列宽</button></div>
          <div class="tbl-wrap"><table ref="bookTable" class="rs-table" :style="{ width: bw.tableWidth.value }" data-test="book-table">
            <colgroup><col v-for="c in bookCols" :key="c.key" :style="bw.colStyle(c)" /></colgroup>
            <tr>
              <th v-for="(c, i) in bookCols" :key="c.key" :title="c.name">
                {{ c.name }}
                <span class="rs-grip" role="separator" aria-orientation="vertical" tabindex="0" :aria-label="`调整「${c.name}」列宽`" @pointerdown="bw.startDrag($event, i)" @dblclick="bw.setWidth(c.key, null)" @keydown.left.prevent="bw.nudge($event, c.key, -10)" @keydown.right.prevent="bw.nudge($event, c.key, 10)" />
              </th>
            </tr>
            <tr v-for="b in d.books" :key="b.id" class="click" @click="world.selectBook(b.id)">
              <td>{{ b.seq }}</td>
              <td><b>《{{ b.name }}》</b> <span v-if="world.bookId === b.id" class="pill p-ok">当前</span></td>
              <td>{{ b.n_chapters }}</td>
              <td>{{ fmtWords(b.words) }}</td>
              <td class="small">{{ b.last_edited ? when(b.last_edited) : '—' }}</td>
              <td class="muted small" style="white-space: pre-wrap">{{ shortSummary(b) || '—' }}<a v-if="cut(b.summary)" href="#" style="margin-left: 4px; white-space: nowrap" @click.prevent.stop="toggleSummary(b.id)">{{ openSummary.has(b.id) ? '收起' : '展开' }}</a></td>
              <td v-if="canWrite" @click.stop>
                <div class="row" style="gap: 6px; flex-wrap: nowrap">
                  <button class="btn sm" @click="editBook(b.id)">编辑</button>
                  <button class="btn sm" style="color: var(--err)" @click="askDelete(b)">删除</button>
                </div>
              </td>
            </tr>
          </table></div>
        </template>
      </div>
      <div class="card" style="margin-top: 14px" v-if="Object.keys(d.stats.entities_by_type).length">
        <h3>设定分布</h3>
        <div class="row">
          <span v-for="(n, t) in d.stats.entities_by_type" :key="t" class="tag" style="margin: 0"><span class="dot" :style="{ background: TYPE_COLOR[t] ?? 'var(--muted)' }" /> {{ t }} {{ n }}</span>
        </div>
      </div>
    </template>
    <NewBookModal v-model:show="showEdit" :book="editing" @saved="load" />
    <ConfirmDialog v-model:show="showDel" :title="`删除《${delTarget?.name ?? ''}》？`" ok-text="删除" danger :loading="delBusy" :ok-disabled="!!delTarget?.n_chapters && delName.trim() !== delTarget?.name" @ok="doDelete">
      <p v-if="delTarget?.n_chapters" class="muted">书里的 {{ delTarget.n_chapters }} 章（{{ fmtWords(delTarget.words) }} 字）会一起放进回收站，30 天内可以在回收站整本恢复，之后自动彻底删除。</p>
      <p v-else class="muted">这本书还没有章节。删除后 30 天内可以在回收站恢复。</p>
      <label v-if="delTarget?.n_chapters" class="field"><span>输入书名确认</span><input v-model="delName" class="input" :placeholder="delTarget.name" @keydown.enter.prevent="delName.trim() === delTarget.name && doDelete()" /></label>
    </ConfirmDialog>
  </div>
</template>

<style scoped>
.guide-grid { grid-template-columns: repeat(5, 1fr); }
@media (max-width: 1199px) { .guide-grid { grid-template-columns: repeat(3, 1fr); } }
@media (max-width: 767px) { .guide-grid { grid-template-columns: 1fr; gap: 8px; } }
</style>
