<script setup lang="ts">
import USelect from '@/components/ui/USelect.vue'
// 章节列表：用摘要模式 + 分页（GET /chapters?fields=brief&paged=1&limit=50&offset=&q=），不再整本拉章纲，也不再拉整棵大纲树。
// 电脑 / 平板：分页器；手机：「加载更多」追加。卷名来自 GET /outline/volumes（只有卷的几个短字段）。
// 章纲只显示预览（前 120 字），点「展开全文」才 GET /chapters/{id} 取全文；删除沿用 If-Match + shift。
import { computed, onMounted, onBeforeUnmount, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useMessage } from 'naive-ui'
import { api, ConflictError } from '@/api/client'
import { fetchChapterPage, type ChapterBrief } from '@/api/brief'
import { useOutlineExpand } from '@/composables/useOutlineExpand'
import { useWorldStore } from '@/stores/world'
import { useCan } from '@/composables/useCan'
import EmptyState from '@/components/EmptyState.vue'
import LoadingSkeleton from '@/components/LoadingSkeleton.vue'
import ConfirmDialog from '@/components/ConfirmDialog.vue'
import UPager from '@/components/ui/UPager.vue'
import ChapterCreateModal from '@/components/fb/ChapterCreateModal.vue'
import ChapterOutlineModal from '@/components/fb/ChapterOutlineModal.vue'
import { useViewport } from '@/composables/useViewport'
import { cn, errText, inRange, rangeText } from '@/components/fb/util'

type Ch = ChapterBrief
interface Vol { id: string; book_id: string; name: string; seq: number; chapters: (number | null)[]; goal?: string | null }

const PAGE = 50
const route = useRoute()
const router = useRouter()
const world = useWorldStore()
const { write: canWrite } = useCan()
const msg = useMessage()
const { isPhone, isCompact } = useViewport()
const w = computed(() => route.params.world as string)

const sel = ref<string>(world.bookId ?? '') // '' = 全部书
const kw = ref('')
const q = ref('') // 防抖后的关键字
const page = ref(1) // 电脑 / 平板：当前页；手机：已加载到第几页
const rows = ref<Ch[]>([])
const total = ref(0)
const vols = ref<Vol[]>([])
const loading = ref(true) // 首屏骨架
const busy = ref(false) // 翻页 / 加载更多中
const error = ref('')
const showNew = ref(false)
const delTarget = ref<Ch | null>(null)
const showDel = ref(false)
const delBusy = ref(false)
const editId = ref<string | null>(null)
const showEdit = ref(false)
let seq = 0

async function load(mode: 'page' | 'more' | 'keep' = 'page') {
  const my = ++seq
  busy.value = true
  error.value = ''
  try {
    const base = { book: sel.value || undefined, q: q.value.trim() || undefined }
    // keep：删除 / 编辑后原地刷新。手机重取已加载的全部（≤500），电脑重取当前页
    const r = isPhone.value
      ? await fetchChapterPage(w.value, { ...base, limit: mode === 'more' ? PAGE : Math.min(500, Math.max(PAGE, page.value * PAGE)), offset: mode === 'more' ? (page.value - 1) * PAGE : 0 })
      : await fetchChapterPage(w.value, { ...base, limit: PAGE, offset: (page.value - 1) * PAGE })
    if (my !== seq) return
    if (!r.items.length && r.total > 0 && page.value > 1 && !isPhone.value) { // 删光了最后一页
      page.value = Math.ceil(r.total / PAGE)
      return void load(mode)
    }
    rows.value = mode === 'more' ? [...rows.value, ...r.items] : r.items
    total.value = r.total
  } catch (e) {
    if (my === seq) error.value = errText(e)
  } finally {
    if (my === seq) loading.value = busy.value = false
  }
}
async function loadVols() {
  try {
    vols.value = await api.get<Vol[]>(`/worlds/${w.value}/outline/volumes`, { query: { book: sel.value || undefined }, quiet: true })
  } catch {
    vols.value = [] // 卷名只影响分组标题，不阻断列表
  }
}
/** 回到第 1 页重新取（换书 / 搜索 / 换设备类型）。 */
function reset() {
  page.value = 1
  rows.value = []
  loading.value = true
  void load()
}
let timer: number | undefined
watch(kw, (v) => {
  window.clearTimeout(timer)
  timer = window.setTimeout(() => { q.value = v }, 300)
})
onBeforeUnmount(() => window.clearTimeout(timer))
watch(q, reset)
watch(isPhone, reset)
watch(sel, () => { void loadVols(); reset() })
watch(w, () => { kw.value = q.value = ''; sel.value = world.bookId ?? ''; void loadVols(); reset() })
onMounted(() => {
  void loadVols()
  void load()
})
const onPage = () => {
  void load()
  window.scrollTo?.({ top: 0, behavior: 'smooth' })
}
const more = () => { page.value++; void load('more') }
const hasMore = computed(() => rows.value.length < total.value)

// ---- 分组：书 → 卷（只对当前页 / 已加载的行分组；连续的行才会并入同一组）----
interface Group { key: string; title: string; sub: string; rows: Ch[] }
interface BookGroup { id: string; name: string; groups: Group[] }
const bookGroups = computed<BookGroup[]>(() => {
  const out: BookGroup[] = []
  for (const c of rows.value) {
    let b = out[out.length - 1]
    if (!b || b.id !== c.book_id) out.push((b = { id: c.book_id, name: world.books.find((x) => x.id === c.book_id)?.name ?? '（未知书）', groups: [] }))
    const vs = vols.value.filter((v) => v.book_id === c.book_id).sort((x, y) => x.seq - y.seq)
    const vi = vs.findIndex((v) => inRange(v.chapters, c.no))
    const key = vi < 0 ? `${c.book_id}:loose` : vs[vi].id
    let g = b.groups[b.groups.length - 1]
    if (!g || g.key !== key) {
      b.groups.push((g = vi < 0
        ? { key, title: vs.length ? '未分卷' : '全部章节', sub: '', rows: [] }
        : { key, title: `第${cn(vi)}卷 · ${vs[vi].name}`, sub: rangeText(vs[vi].chapters) + (vs[vi].goal ? ' · ' + vs[vi].goal : ''), rows: [] }))
    }
    g.rows.push(c)
  }
  return out
})

const open = (c: Ch) => router.push({ name: 'chapter-editor', params: { world: w.value, id: c.id } })
const pct = (c: Ch) => (c.target_words ? Math.min(100, Math.round(((c.word_count ?? 0) / c.target_words) * 100)) : 0)

// ---- 章纲全文：点「展开全文」才取单章 ----
const { expanded, busy: expBusy, isCut, toggle, outlineOf, hookOf, clear: clearFull } = useOutlineExpand(() => w.value, (m) => msg.error(m))
function edit(c: Ch) {
  editId.value = c.id
  showEdit.value = true
}
async function refreshAfterEdit() {
  clearFull() // 已缓存的全文可能过期
  await load('keep')
}

function askDelete(c: Ch) {
  delTarget.value = c
  showDel.value = true
}
async function doDelete() {
  const c = delTarget.value
  if (!c) return
  delBusy.value = true
  try {
    await api.del(`/worlds/${w.value}/chapters/${c.id}`, { query: { shift: true }, version: c.version })
    clearFull() // 删除会让后面的章号前移
    msg.success(`已删除第 ${c.no} 章（后面的章节章号已前移），可在回收站恢复`)
    showDel.value = false
    await load('keep')
  } catch (e) {
    if (e instanceof ConflictError) {
      showDel.value = false
      await load('keep')
    } else msg.error('删除失败：' + errText(e))
  } finally {
    delBusy.value = false
  }
}
const onCreated = async () => {
  await Promise.all([load('keep'), loadVols()])
}
const range = computed(() => (rows.value.length && !isPhone.value ? `第 ${(page.value - 1) * PAGE + 1}–${(page.value - 1) * PAGE + rows.value.length} 条` : ''))
</script>

<template>
  <div>
    <div class="row ch-head" style="margin-bottom: 12px">
      <h2 style="margin: 0">章节列表</h2>
      <USelect v-model="sel" inline aria-label="选择书">
        <option value="">全部书</option>
        <option v-for="b in world.books" :key="b.id" :value="b.id">{{ b.name }}</option>
      </USelect>
      <div class="ch-search">
        <input v-model="kw" class="input" type="search" placeholder="搜索标题或章号" aria-label="搜索章节标题或章号" />
        <button v-if="kw" class="ch-clear" aria-label="清除搜索" @click="kw = ''; q = ''">×</button>
      </div>
      <span class="muted small">{{ q.trim() ? `「${q.trim()}」匹配 ${total} 章` : `共 ${total} 章` }}<template v-if="range"> · {{ range }}</template></span>
      <button v-if="canWrite" class="btn sm pri" style="margin-left: auto" @click="showNew = true">＋ 新建章节</button>
    </div>

    <LoadingSkeleton v-if="loading" :rows="6" />
    <div v-else-if="error" class="banner err">加载失败：{{ error }} <button class="btn sm" @click="load()">重试</button></div>
    <EmptyState v-else-if="!world.books.length" title="还没有书" hint="先在顶栏新建一本书，再来添加章节" />
    <EmptyState v-else-if="!rows.length" :title="q.trim() ? '没有匹配的章节' : '这里还没有章节'" :hint="q.trim() ? '换个标题关键字，或直接输入章号' : '可以直接新建章节，或到大纲页先写章纲'">
      <button v-if="q.trim()" class="btn" @click="kw = ''; q = ''">清除搜索</button>
      <button v-else-if="canWrite" class="btn pri" @click="showNew = true">＋ 新建章节</button>
    </EmptyState>
    <div v-else :class="{ 'ch-busy': busy }">
      <div v-for="b in bookGroups" :key="b.id" style="margin-bottom: 18px">
        <h3 v-if="bookGroups.length > 1 || !sel" style="margin: 0 0 6px">📕 {{ b.name }}</h3>
        <div v-for="g in b.groups" :key="g.key" class="card" style="margin-bottom: 10px; padding: 0">
          <div class="row ch-ghead">
            <b>{{ g.title }}</b><span class="muted small">{{ g.sub }}</span><span class="muted small" style="margin-left: auto">本页 {{ g.rows.length }} 章</span>
          </div>
          <!-- 手机 / 平板：卡片列表（表格在 <1200 太挤） -->
          <div v-if="isCompact" class="ch-cards">
            <div v-for="c in g.rows" :key="c.id" class="ch-card" @click="open(c)">
              <div class="ch-card-top">
                <span class="ch-no">第 {{ c.no }} 章</span>
                <b class="ch-title">{{ c.title || '（未命名）' }}</b>
                <span class="pill" :class="c.has_body ? 'p-ok' : 'p-warn'">{{ c.has_body ? '已写' : '未写' }}</span>
              </div>
              <div v-if="outlineOf(c)" class="small ch-text" :class="{ clamp: !expanded.has(c.id) }">{{ outlineOf(c) }}<template v-if="isCut(c) && !expanded.has(c.id)">…</template></div>
              <div v-if="hookOf(c)" class="small muted ch-text" :class="{ clamp: !expanded.has(c.id) }">钩子：{{ hookOf(c) }}</div>
              <button v-if="isCut(c)" class="ch-more" :disabled="expBusy.has(c.id)" @click.stop="toggle(c)">{{ expBusy.has(c.id) ? '加载中…' : expanded.has(c.id) ? '收起' : '展开全文' }}</button>
              <div class="small muted" style="margin-top: 6px">{{ c.word_count ?? 0 }} / {{ c.target_words ?? '—' }} 字</div>
              <div v-if="c.target_words" class="ch-bar"><div :style="{ width: pct(c) + '%' }" /></div>
              <div v-if="canWrite" class="ch-ops" @click.stop>
                <button class="btn sm" @click="open(c)">编辑</button>
                <button class="btn sm" @click="edit(c)">改章纲</button>
                <button class="btn sm" style="color: var(--err)" @click="askDelete(c)">删除</button>
              </div>
            </div>
          </div>
          <table v-else>
            <thead>
              <tr><th style="width: 80px">章号</th><th style="width: 180px">标题</th><th style="width: 150px">字数 / 目标</th><th style="width: 80px">状态</th><th>章纲摘要</th><th v-if="canWrite" style="width: 190px" /></tr>
            </thead>
            <tbody>
              <tr v-for="c in g.rows" :key="c.id" class="click" @click="open(c)">
                <td>第 {{ c.no }} 章</td>
                <td><b>{{ c.title || '（未命名）' }}</b></td>
                <td class="small">
                  {{ c.word_count ?? 0 }} / {{ c.target_words ?? '—' }}
                  <div v-if="c.target_words" style="background: var(--line); border-radius: 4px; height: 5px; margin-top: 3px"><div :style="{ width: pct(c) + '%', background: 'var(--brand)', height: '5px', borderRadius: '4px' }" /></div>
                </td>
                <td><span class="pill" :class="c.has_body ? 'p-ok' : 'p-warn'">{{ c.has_body ? '已写' : '未写' }}</span></td>
                <td class="small">
                  <div class="ch-text" :class="{ clamp: !expanded.has(c.id) }">{{ outlineOf(c) || '—' }}<template v-if="isCut(c) && !expanded.has(c.id)">…</template></div>
                  <div v-if="hookOf(c)" class="muted ch-text" :class="{ clamp: !expanded.has(c.id) }">钩子：{{ hookOf(c) }}</div>
                  <button v-if="isCut(c)" class="ch-more" :disabled="expBusy.has(c.id)" @click.stop="toggle(c)">{{ expBusy.has(c.id) ? '加载中…' : expanded.has(c.id) ? '收起' : '展开全文' }}</button>
                </td>
                <td v-if="canWrite" @click.stop>
                  <div class="row" style="gap: 6px; flex-wrap: nowrap">
                    <button class="btn sm" @click="open(c)">编辑</button>
                    <button class="btn sm" @click="edit(c)">改章纲</button>
                    <button class="btn sm" style="color: var(--err)" @click="askDelete(c)">删除</button>
                  </div>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
      <div v-if="isPhone" class="ch-loadmore">
        <button v-if="hasMore" class="btn" :disabled="busy" @click="more">{{ busy ? '加载中…' : `加载更多（已显示 ${rows.length} / ${total}）` }}</button>
        <span v-else class="muted small">已显示全部 {{ total }} 章</span>
      </div>
      <UPager v-else v-model:page="page" :total="total" :page-size="PAGE" :disabled="busy" @update:page="onPage" />
    </div>

    <ChapterCreateModal v-model:show="showNew" :world-id="w" :books="world.books" :book-id="sel || world.bookId" @saved="onCreated" />
    <ChapterOutlineModal v-model:show="showEdit" :world-id="w" :chapter-id="editId" @saved="refreshAfterEdit" @conflict="refreshAfterEdit" />
    <ConfirmDialog v-model:show="showDel" title="删除这一章？" :content="delTarget ? `第 ${delTarget.no} 章「${delTarget.title ?? ''}」${delTarget.has_body ? '已有正文，' : ''}会进入回收站，后面的章节章号自动前移一位。` : ''" ok-text="删除" danger :loading="delBusy" @ok="doDelete" />
  </div>
</template>

<style scoped>
.ch-cards { padding: 8px; display: grid; gap: 8px; }
@media (min-width: 768px) { .ch-cards { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
.ch-card { border: 1px solid var(--line); border-radius: 10px; padding: 10px 12px; background: var(--panel); cursor: pointer; }
.ch-card:active { background: var(--panel2); }
.ch-card-top { display: flex; align-items: center; gap: 8px; }
.ch-no { color: var(--muted); font-size: 12px; white-space: nowrap; }
.ch-title { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.ch-text { margin-top: 6px; white-space: pre-wrap; word-break: break-word; }
.ch-text.clamp { display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
.ch-more { margin-top: 4px; padding: 0; border: 0; background: none; color: var(--brand); font: inherit; font-size: 12px; cursor: pointer; }
.ch-more:disabled { opacity: .6; cursor: default; }
.ch-more:hover:not(:disabled) { text-decoration: underline; }
.ch-ghead { padding: 10px 14px; background: var(--panel2); border-radius: 10px 10px 0 0; }
.ch-search { position: relative; width: 240px; max-width: 100%; }
.ch-search .input { padding-right: 30px; }
.ch-search .input::-webkit-search-cancel-button { display: none; }
.ch-clear { position: absolute; right: 6px; top: 50%; transform: translateY(-50%); width: 22px; height: 22px; border: 0; border-radius: 50%; background: var(--line); color: var(--muted); cursor: pointer; line-height: 1; font-size: 15px; }
.ch-clear:hover { background: var(--brand2); color: var(--brand); }
.ch-busy { opacity: .55; transition: opacity .15s; pointer-events: none; }
.ch-loadmore { display: flex; justify-content: center; padding: 6px 0 14px; }
.ch-loadmore .btn { width: 100%; min-height: 44px; }
.ch-bar { background: var(--line); border-radius: 4px; height: 4px; margin-top: 4px; }
.ch-bar > div { background: var(--brand); height: 4px; border-radius: 4px; }
.ch-ops { display: flex; gap: 8px; margin-top: 8px; }
.ch-ops .btn { flex: 1; }
@media (max-width: 767px) {
  .ch-search { flex: 1 1 100%; width: 100%; }
  .ch-head > .btn { margin-left: 0 !important; flex: 1 1 100%; }
}
</style>
