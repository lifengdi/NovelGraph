<script setup lang="ts">
import USelect from '@/components/ui/USelect.vue'
// 大纲：总纲 / 卷纲 / 章纲 / 结构树；对照 demo/app8.js drawOutline/editTotal/editVolume/editArc/editChapterOutline/writeCh。
// 数据：GET /worlds/{w}/outline?book=&brief=1（书 → 卷 → 分段 → 章，含每卷埋下 / 回收的伏笔）。
// 摘要模式：章只有 outline_preview（前 120 字）/ outline_len / hook_preview，分段只有 summary_preview；预览只用来显示，
// 展开全文时取单章，编辑时（ChapterOutlineModal / 分段编辑）先取全文再改，绝不把预览写回。
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useMessage } from 'naive-ui'
import { api, ConflictError } from '@/api/client'
import { useOutlineExpand } from '@/composables/useOutlineExpand'
import UPager from '@/components/ui/UPager.vue'
import { useWorldStore } from '@/stores/world'
import InlineText from '@/components/ui/InlineText.vue'
import OutlineEncNotice from '@/components/OutlineEncNotice.vue'
import EmptyState from '@/components/EmptyState.vue'
import LoadingSkeleton from '@/components/LoadingSkeleton.vue'
import ConfirmDialog from '@/components/ConfirmDialog.vue'
import ChapterCreateModal from '@/components/fb/ChapterCreateModal.vue'
import ChapterOutlineModal from '@/components/fb/ChapterOutlineModal.vue'
import TotalOutlineModal, { type BookOutline } from '@/components/fb/TotalOutlineModal.vue'
import VolumeFormModal, { type VolumeRow } from '@/components/fb/VolumeFormModal.vue'
import ArcFormModal, { type ArcRow } from '@/components/fb/ArcFormModal.vue'
import { useViewport } from '@/composables/useViewport'
import { cn, errText, fmtWords, inRange, rangeText } from '@/components/fb/util'

/** 大纲树里的章节点（摘要模式）：没有 outline / hook 全文 */
interface ChNode { id: string; no: number; title: string | null; outline_preview: string | null; outline_len: number; hook_preview: string | null; word_count: number | null; target_words: number | null; has_body: boolean }
/** 分段节点（摘要模式）：summary_preview 最多 120 字 */
type ArcNode = Omit<ArcRow, 'summary'> & { summary_preview: string | null; chapter_ids: string[] }
interface FsRef { id: string; title: string; status: string }
interface VolNode extends Omit<VolumeRow, 'chapters'> {
  range: (number | null)[]; arcs: ArcNode[]; chapters: ChNode[]
  foreshadows_planted: FsRef[]; foreshadows_paid: FsRef[]
}
interface BookNode extends BookOutline { volumes: VolNode[]; loose_chapters: ChNode[] }

const route = useRoute()
const router = useRouter()
const world = useWorldStore()
const msg = useMessage()
const { isPhone } = useViewport()
// 手机：卷纲卡片默认只显示标题和进度，点开才看全部细节
const openVols = ref(new Set<string>())
const toggleVol = (id: string) => (openVols.value.has(id) ? openVols.value.delete(id) : openVols.value.add(id), (openVols.value = new Set(openVols.value)))
const volOpen = (id: string) => !isPhone.value || openVols.value.has(id)
const w = computed(() => route.params.world as string)
const tabs = ['总纲', '卷纲', '章纲', '结构树'] as const
const tab = ref<(typeof tabs)[number]>('卷纲')
const volSel = ref('') // '' = 全部卷（volume id）

const bk = ref<BookNode | null>(null)
const loading = ref(true)
const error = ref('')

async function load() {
  clearFull() // 重新取树后，缓存的章纲全文可能已过期
  if (!world.bookId) {
    bk.value = null
    loading.value = false
    return
  }
  loading.value = true
  error.value = ''
  try {
    bk.value = (await api.get<BookNode[]>(`/worlds/${w.value}/outline`, { query: { book: world.bookId, brief: 1 } }))[0] ?? null
    if (volSel.value && !bk.value?.volumes.some((v) => v.id === volSel.value)) volSel.value = ''
  } catch (e) {
    error.value = errText(e)
  } finally {
    loading.value = false
  }
}
onMounted(load)
watch(() => world.bookId, load)

/** 写操作 409：数据已被改，刷新。 */
async function reload() {
  msg.warning('数据已被他人修改，已刷新')
  await load()
}

const vols = computed(() => bk.value?.volumes ?? [])
const allChapters = computed<ChNode[]>(() => [...vols.value.flatMap((v) => v.chapters), ...(bk.value?.loose_chapters ?? [])].sort((a, b) => a.no - b.no))
const volIdx = (v: VolNode) => vols.value.indexOf(v)
const shownVols = computed(() => (volSel.value ? vols.value.filter((v) => v.id === volSel.value) : vols.value))
const volOf = (no: number) => vols.value.find((v) => inRange(v.range, no))
const arcOf = (no: number) => volOf(no)?.arcs.find((a) => inRange(a.chapters, no))
const planned = computed(() => {
  const last = vols.value.map((v) => v.range[1]).filter((x): x is number => x != null)
  return vols.value.some((v) => v.range[1] == null) ? Math.max(0, ...allChapters.value.map((c) => c.no)) : last.length ? Math.max(...last) - 1 : 0
})
const avgTarget = computed(() => {
  const t = allChapters.value.map((c) => c.target_words).filter((x): x is number => !!x)
  return t.length ? t.reduce((a, b) => a + b, 0) / t.length : 3000
})
const chaptersOfVol = (v: VolNode) => {
  const [a, b] = v.range
  return b != null && a != null ? b - a : v.chapters.length
}
const chChapters = computed(() => (volSel.value ? (vols.value.find((v) => v.id === volSel.value)?.chapters ?? []) : allChapters.value))
// 章纲页：数据已在本地（摘要），按 50 条分页渲染，避免一次画几百行；手机用「显示更多」
const CH_PAGE = 50
const chPage = ref(1)
const chShown = computed(() => (isPhone.value ? chChapters.value.slice(0, chPage.value * CH_PAGE) : chChapters.value.slice((chPage.value - 1) * CH_PAGE, chPage.value * CH_PAGE)))
watch([volSel, tab, isPhone], () => (chPage.value = 1))
// 章纲预览 → 展开全文（取单章）；分段简介同理
const { expanded, busy: expBusy, isCut, toggle, outlineOf, hookOf, clear: clearFull } = useOutlineExpand(() => w.value, (m) => msg.error(m))
const cut = (t: string | null | undefined, n: number) => ((t ?? '').length > n ? (t ?? '').slice(0, n) + '…' : (t ?? ''))
const arcCut = (a: ArcNode) => (a.summary_preview?.length ?? 0) >= 120

// ---------- 弹窗 ----------
const canWrite = computed(() => world.canWrite)
const showTotal = ref(false)
const showVol = ref(false)
const editVol = ref<VolNode | null>(null)
const showArc = ref(false)
const arcVol = ref<VolNode | null>(null)
const editArc = ref<ArcRow | null>(null)
const showCh = ref(false)
const chId = ref<string | null>(null)
const showNewCh = ref(false)
const delVol = ref<VolNode | null>(null)
const showDelVol = ref(false)

const volDefault = computed<[number, number | null]>(() => {
  const open = vols.value.some((v) => v.range[1] == null)
  const lastEnd = Math.max(1, ...vols.value.map((v) => v.range[1] ?? 1))
  return open ? [Math.max(1, ...allChapters.value.map((c) => c.no)) + 1, null] : [lastEnd, lastEnd + 120]
})
const arcDefault = computed<[number, number | null]>(() => {
  const v = arcVol.value
  if (!v) return [1, null]
  const end = Math.max(v.range[0] ?? 1, ...v.arcs.map((a) => a.chapters[1] ?? 0))
  return [end, v.range[1]]
})
function openVol(v: VolNode | null) {
  editVol.value = v
  showVol.value = true
}
/** 分段编辑：简介预览可能被截断，先取全文再打开编辑（后端没有单个分段的接口，只能取一次完整大纲树并挑出这一段）。 */
async function openArc(v: VolNode, a: ArcNode | null) {
  let row: ArcRow | null = null
  if (a) {
    const { summary_preview, chapter_ids, ...rest } = a
    void chapter_ids
    row = { ...rest, summary: summary_preview }
    if (arcCut(a)) {
      arcBusy.value = a.id
      try {
        const fullTree = await api.get<BookNode[]>(`/worlds/${w.value}/outline`, { query: { book: world.bookId } })
        const f = fullTree[0]?.volumes.flatMap((x) => x.arcs).find((x) => x.id === a.id) as unknown as ArcRow | undefined
        if (!f) return void (msg.warning('分段已不存在，已刷新'), await load())
        row = { ...rest, summary: f.summary, version: f.version }
      } catch (e) {
        return void msg.error('取分段全文失败：' + errText(e))
      } finally {
        arcBusy.value = ''
      }
    }
  }
  arcVol.value = v
  editArc.value = row
  showArc.value = true
}
const arcBusy = ref('')
function openCh(id: string | null) {
  chId.value = id
  showCh.value = true
}
async function doDelVol() {
  const v = delVol.value
  if (!v) return
  try {
    await api.del(`/worlds/${w.value}/outline/volumes/${v.id}`, { version: v.version })
    msg.success('卷纲已删除（章纲和正文保留）')
    showDelVol.value = false
    await load()
  } catch (e) {
    showDelVol.value = false
    if (e instanceof ConflictError) await reload()
    else msg.error('删除失败：' + errText(e))
  }
}
/** 总纲里的长文本就地保存：PUT /books/{id}，If-Match = book.version；409 走页面原有的刷新提示。 */
async function saveBookField(field: 'core' | 'main_line', text: string) {
  const b = bk.value!
  await api.put(`/worlds/${w.value}/books/${b.id}`, { core: b.core ?? '', theme: b.theme ?? '', main_line: b.main_line ?? '', sub_lines: b.sub_lines ?? [], writing_rules: b.writing_rules ?? [], [field]: text.trim() }, { version: b.version })
  msg.success('总纲已保存')
  await load()
  void world.loadBooks(w.value)
}
const goWrite = (id: string) => router.push({ name: 'chapter-editor', params: { world: w.value, id } })
const goFs = (id: string) => router.push({ name: 'foreshadows', params: { world: w.value }, query: { open: id } })
const seeVolume = (v: VolNode, t: (typeof tabs)[number]) => {
  volSel.value = v.id
  tab.value = t
}
const pct = (v: VolNode) => {
  const t = chaptersOfVol(v)
  return t ? Math.min(100, (v.chapters.filter((c) => c.has_body).length / t) * 100) : 0
}
</script>

<template>
  <div>
    <div class="row ol-head" style="margin-bottom: 12px">
      <h2 style="margin: 0">大纲</h2>
      <USelect v-if="world.books.length> 1" inline :value="world.bookId" aria-label="选择书" @change="world.selectBook(($event.target as HTMLSelectElement).value)">
        <option v-for="b in world.books" :key="b.id" :value="b.id">{{ b.name }}</option>
      </USelect>
      <span class="muted small">总纲 → 卷纲 → 分段 → 章纲，章节编辑页右侧会同步显示</span>
    </div>

    <OutlineEncNotice />
    <EmptyState v-if="!world.bookId" title="还没有书" hint="先在顶栏新建一本书，再来写大纲" />
    <LoadingSkeleton v-else-if="loading" :rows="6" />
    <div v-else-if="error" class="banner err">加载失败：{{ error }} <button class="btn sm" @click="load">重试</button></div>
    <template v-else-if="bk">
      <div class="tabs"><button v-for="t in tabs" :key="t" :class="{ on: t === tab }" @click="tab = t">{{ t }}</button></div>

      <!-- 总纲 -->
      <template v-if="tab === '总纲'">
        <div class="card">
          <div class="row"><h3 style="margin: 0">总纲 · {{ bk.name }}</h3><button v-if="canWrite" class="btn sm" style="margin-left: auto" @click="showTotal = true">编辑</button></div>
          <div style="margin-top: 12px">
            <InlineText label="一句话核心" :model-value="bk.core" :can-edit="canWrite" :min-rows="3" :markdown="false" :save="(t) => saveBookField('core', t)" @conflict="reload" />
            <InlineText label="主线" :model-value="bk.main_line" :can-edit="canWrite" :save="(t) => saveBookField('main_line', t)" @conflict="reload" data-testid="outline-main-line" />
          </div>
          <div class="kv" style="margin-top: 4px">
            <div>主题</div><div>{{ bk.theme || '—' }}</div>
            <div>副线</div>
            <div><template v-if="bk.sub_lines?.length"><div v-for="(l, i) in bk.sub_lines" :key="i"><b>{{ l.name }}</b>：{{ l.text }}</div></template><template v-else>—</template></div>
            <div>写作总规则</div>
            <div><template v-if="bk.writing_rules?.length"><div v-for="(r, i) in bk.writing_rules" :key="i">· {{ r }}</div></template><template v-else>—</template></div>
            <div>规模</div>
            <div>{{ vols.length }} 卷 · 计划 {{ planned }} 章 · 约 {{ fmtWords(Math.round(planned * avgTarget)) }} 字 · 已写 {{ allChapters.filter((c) => c.has_body).length }} / {{ allChapters.length }} 章</div>
          </div>
        </div>
        <div class="card" style="margin-top: 14px">
          <h3>分卷一览</h3>
          <div v-if="isPhone" class="ol-list">
            <div v-for="v in vols" :key="v.id" class="ol-item" @click="seeVolume(v, '卷纲')">
              <div><b>第{{ cn(volIdx(v)) }}卷 · {{ v.name }}</b> <span class="muted small">{{ rangeText(v.range) }}</span></div>
              <div v-if="v.goal" class="small" style="margin-top: 4px">目标：{{ v.goal }}</div>
              <div v-if="v.enemy_note" class="small muted">大敌：{{ v.enemy_note }}</div>
            </div>
            <div v-if="!vols.length" class="muted small">还没有卷纲</div>
          </div>
          <table v-else>
            <thead><tr><th>卷</th><th>卷名</th><th>章节</th><th>地图</th><th>境界</th><th>大敌</th><th>目标</th></tr></thead>
            <tbody>
              <tr v-for="v in vols" :key="v.id" class="click" @click="seeVolume(v, '卷纲')">
                <td>{{ cn(volIdx(v)) }}</td><td><b>{{ v.name }}</b></td><td>{{ rangeText(v.range) }}</td><td>{{ v.map_note }}</td><td>{{ v.realm_note }}</td><td>{{ v.enemy_note }}</td><td>{{ v.goal }}</td>
              </tr>
              <tr v-if="!vols.length"><td colspan="7" class="muted">还没有卷纲</td></tr>
            </tbody>
          </table>
        </div>
      </template>

      <!-- 卷纲 -->
      <template v-else-if="tab === '卷纲'">
        <div class="row" style="margin-bottom: 10px">
          <USelect v-model="volSel" inline aria-label="选择卷">
            <option value="">全部卷</option>
            <option v-for="v in vols" :key="v.id" :value="v.id">第{{ cn(volIdx(v)) }}卷 {{ v.name }}</option>
          </USelect>
          <button v-if="canWrite" class="btn sm pri" @click="openVol(null)">＋ 新建卷</button>
        </div>
        <EmptyState v-if="!shownVols.length" title="还没有卷纲" hint="新建一卷，指定它覆盖的章节范围" />
        <div v-for="v in shownVols" :key="v.id" class="card" style="margin-bottom: 12px">
          <div class="row ol-vol-head" :class="{ tap: isPhone }" @click="isPhone && toggleVol(v.id)">
            <h3 style="margin: 0">第{{ cn(volIdx(v)) }}卷 · {{ v.name }}</h3>
            <span v-if="isPhone" class="ol-caret" :class="{ on: volOpen(v.id) }">▾</span>
            <span class="muted small">{{ rangeText(v.range) }} · {{ chaptersOfVol(v) }} 章 · 约 {{ fmtWords(Math.round(chaptersOfVol(v) * avgTarget)) }} 字</span>
            <span v-show="volOpen(v.id)" class="row ol-vol-ops" style="margin-left: auto" @click.stop>
              <button v-if="canWrite" class="btn sm" @click="openVol(v)">编辑卷纲</button>
              <button v-if="canWrite" class="btn sm" @click="openArc(v, null)">＋ 分段</button>
              <button class="btn sm" @click="seeVolume(v, '章纲')">看章纲</button>
              <button v-if="canWrite" class="btn sm" style="color: var(--err)" @click="delVol = v; showDelVol = true">删除</button>
            </span>
          </div>
          <div v-show="volOpen(v.id)" class="grid g2" style="margin-top: 10px">
            <div class="kv small">
              <div>地图</div><div>{{ v.map_note || '—' }}</div>
              <div>境界</div><div>{{ v.realm_note || '—' }}</div>
              <div>本卷大敌</div><div>{{ v.enemy_note || '—' }}</div>
              <div>本卷目标</div><div>{{ v.goal || '—' }}</div>
              <div>卷末钩子</div><div>{{ v.hook || '—' }}</div>
              <div>写作进度</div>
              <div>
                <div style="background: var(--line); border-radius: 4px; height: 8px; margin-top: 8px"><div :style="{ width: pct(v) + '%', background: 'var(--brand)', height: '8px', borderRadius: '4px' }" /></div>
                <span class="muted">已写 {{ v.chapters.filter((c) => c.has_body).length }} / {{ chaptersOfVol(v) }} 章</span>
              </div>
            </div>
            <div>
              <b class="small">分段</b>
              <div class="steps">
                <div v-for="a in v.arcs" :key="a.id" :style="canWrite ? 'cursor:pointer' : ''" @click="canWrite && openArc(v, a)">
                  <b>{{ rangeText(a.chapters) }}</b> · {{ a.name }}<span v-if="arcBusy === a.id" class="muted small"> 加载中…</span><div v-if="a.summary_preview" class="small muted">{{ a.summary_preview }}<template v-if="arcCut(a)">…</template></div>
                </div>
                <div v-if="!v.arcs.length" class="muted small">（还没有分段）</div>
              </div>
              <b class="small">本卷埋下的伏笔（{{ v.foreshadows_planted.length }}）</b>
              <div class="small">
                <template v-for="(f, i) in v.foreshadows_planted" :key="f.id"><a href="#" @click.prevent="goFs(f.id)">{{ f.title }}</a>{{ i < v.foreshadows_planted.length - 1 ? '、' : '' }}</template>
                <template v-if="!v.foreshadows_planted.length">—</template>
              </div>
              <b class="small">本卷回收的伏笔（{{ v.foreshadows_paid.length }}）</b>
              <div class="small">
                <template v-for="(f, i) in v.foreshadows_paid" :key="f.id"><a href="#" @click.prevent="goFs(f.id)">{{ f.title }}</a>{{ i < v.foreshadows_paid.length - 1 ? '、' : '' }}</template>
                <template v-if="!v.foreshadows_paid.length">—</template>
              </div>
            </div>
          </div>
        </div>
      </template>

      <!-- 章纲 -->
      <template v-else-if="tab === '章纲'">
        <div class="row" style="margin-bottom: 10px">
          <USelect v-model="volSel" inline aria-label="选择卷">
            <option value="">全部卷</option>
            <option v-for="v in vols" :key="v.id" :value="v.id">第{{ cn(volIdx(v)) }}卷 {{ v.name }}</option>
          </USelect>
          <button v-if="canWrite" class="btn sm pri" @click="showNewCh = true">＋ 新建章纲</button>
          <span class="muted small">共 {{ chChapters.length }} 章有章纲或正文</span>
        </div>
        <div v-if="isPhone" class="ol-list">
          <div v-for="c in chShown" :key="c.id" class="ol-item">
            <div class="ol-top"><span class="muted small">第 {{ c.no }} 章</span><b style="flex: 1; min-width: 0">{{ c.title || '—' }}</b><span class="pill" :class="c.has_body ? 'p-ok' : 'p-warn'">{{ c.has_body ? '已写' : '只有章纲' }}</span></div>
            <div v-if="outlineOf(c)" class="small ol-text" :class="{ clamp: !expanded.has(c.id) }">{{ outlineOf(c) }}<template v-if="isCut(c) && !expanded.has(c.id)">…</template></div>
            <div v-if="hookOf(c)" class="small muted ol-text" :class="{ clamp: !expanded.has(c.id) }">钩子：{{ hookOf(c) }}</div>
            <button v-if="isCut(c)" class="ol-more" :disabled="expBusy.has(c.id)" @click="toggle(c)">{{ expBusy.has(c.id) ? '加载中…' : expanded.has(c.id) ? '收起' : '展开全文' }}</button>
            <div class="ol-ops"><button v-if="canWrite" class="btn sm" @click="openCh(c.id)">编辑章纲</button><button class="btn sm pri" @click="goWrite(c.id)">去写这一章</button></div>
          </div>
          <div v-if="!chChapters.length" class="muted small">还没有章纲</div>
          <button v-if="chShown.length < chChapters.length" class="btn" style="min-height: 44px" @click="chPage++">显示更多（{{ chShown.length }} / {{ chChapters.length }}）</button>
        </div>
        <div v-else class="card" style="padding: 0">
          <table>
            <thead><tr><th>章</th><th>章名</th><th>所属</th><th>本章事件</th><th>章末钩子</th><th>状态</th><th /></tr></thead>
            <tbody>
              <tr v-for="c in chShown" :key="c.id">
                <td>第 {{ c.no }} 章</td>
                <td><b>{{ c.title || '—' }}</b></td>
                <td class="small"><template v-if="volOf(c.no)">第{{ cn(volIdx(volOf(c.no)!)) }}卷<template v-if="arcOf(c.no)"><br />{{ arcOf(c.no)!.name }}</template></template><template v-else>未分卷</template></td>
                <td class="small">
                  <div class="ol-text" :class="{ clamp: !expanded.has(c.id) }">{{ outlineOf(c) || '—' }}<template v-if="isCut(c) && !expanded.has(c.id)">…</template></div>
                  <button v-if="isCut(c)" class="ol-more" :disabled="expBusy.has(c.id)" @click="toggle(c)">{{ expBusy.has(c.id) ? '加载中…' : expanded.has(c.id) ? '收起' : '展开全文' }}</button>
                </td>
                <td class="small"><div class="ol-text" :class="{ clamp: !expanded.has(c.id) }">{{ hookOf(c) || '—' }}</div></td>
                <td><span class="pill" :class="c.has_body ? 'p-ok' : 'p-warn'">{{ c.has_body ? '已写' : '只有章纲' }}</span></td>
                <td><div class="row" style="gap: 6px"><button v-if="canWrite" class="btn sm" @click="openCh(c.id)">编辑</button><button class="btn sm" @click="goWrite(c.id)">去写这一章</button></div></td>
              </tr>
              <tr v-if="!chChapters.length"><td colspan="7" class="muted">还没有章纲</td></tr>
            </tbody>
          </table>
        </div>
        <UPager v-if="!isPhone" v-model:page="chPage" :total="chChapters.length" :page-size="CH_PAGE" />
      </template>

      <!-- 结构树 -->
      <div v-else class="card">
        <div class="small" style="line-height: 2">
          <b>📕 {{ bk.name }}</b> <span class="muted">{{ (bk.core ?? '').slice(0, 60) }}{{ (bk.core ?? '').length > 60 ? '…' : '' }}</span>
          <details v-for="v in vols" :key="v.id" open class="ol-det" style="margin-left: 16px">
            <summary><b>第{{ cn(volIdx(v)) }}卷 {{ v.name }}</b> <span class="muted">{{ rangeText(v.range) }}{{ v.goal ? ' · ' + v.goal : '' }}</span></summary>
            <details v-for="a in v.arcs" :key="a.id" :open="!isPhone" style="margin-left: 18px">
              <summary>{{ a.name }} <span class="muted">{{ rangeText(a.chapters) }}</span></summary>
              <div v-for="c in v.chapters.filter((x) => a.chapter_ids.includes(x.id))" :key="c.id" style="margin-left: 22px; cursor: pointer" @click="goWrite(c.id)">
                · 第 {{ c.no }} 章 {{ c.title || '' }} <span class="muted">{{ cut(c.outline_preview, 40) }}</span>
              </div>
              <div v-if="!a.chapter_ids.length" style="margin-left: 22px" class="muted">（还没有章节）</div>
            </details>
            <template v-if="v.chapters.some((x) => !v.arcs.some((a) => a.chapter_ids.includes(x.id)))">
              <div class="muted" style="margin-left: 18px">未归入分段</div>
              <div v-for="c in v.chapters.filter((x) => !v.arcs.some((a) => a.chapter_ids.includes(x.id)))" :key="c.id" style="margin-left: 22px; cursor: pointer" @click="goWrite(c.id)">
                · 第 {{ c.no }} 章 {{ c.title || '' }} <span class="muted">{{ cut(c.outline_preview, 40) }}</span>
              </div>
            </template>
          </details>
          <details v-if="bk.loose_chapters.length" open style="margin-left: 16px">
            <summary><b>未分卷</b></summary>
            <div v-for="c in bk.loose_chapters" :key="c.id" style="margin-left: 22px; cursor: pointer" @click="goWrite(c.id)">· 第 {{ c.no }} 章 {{ c.title || '' }} <span class="muted">{{ cut(c.outline_preview, 40) }}</span></div>
          </details>
          <div v-if="!vols.length && !bk.loose_chapters.length" class="muted" style="margin-left: 16px">（还没有卷纲和章节）</div>
        </div>
      </div>
    </template>

    <TotalOutlineModal v-model:show="showTotal" :world-id="w" :book="bk" @saved="load(); world.loadBooks(w)" @conflict="reload" />
    <VolumeFormModal v-if="bk" v-model:show="showVol" :world-id="w" :book-id="bk.id" :volume="editVol ? { ...editVol, chapters: editVol.range } : null" :default-range="volDefault" @saved="load" @conflict="reload" />
    <ArcFormModal v-if="arcVol" v-model:show="showArc" :world-id="w" :volume-id="arcVol.id" :volume-name="`第${cn(volIdx(arcVol))}卷 · ${arcVol.name}`" :volume-range="arcVol.range" :arc="editArc" :default-range="arcDefault" @saved="load" @conflict="reload" />
    <ChapterOutlineModal v-model:show="showCh" :world-id="w" :chapter-id="chId" @saved="load" @conflict="reload" />
    <ChapterCreateModal v-model:show="showNewCh" outline-mode :world-id="w" :books="world.books" :book-id="world.bookId" :next-no="Math.max(0, ...allChapters.map((c) => c.no)) + 1" @saved="load" />
    <ConfirmDialog v-model:show="showDelVol" title="删除这一卷的卷纲？" content="只删除卷纲和它的分段，章纲和正文保留。" ok-text="删除" danger @ok="doDelVol" />
  </div>
</template>

<style scoped>
.steps { border-left: 2px solid var(--line); margin: 6px 0 10px 6px; padding-left: 14px; }
.steps > div { position: relative; margin-bottom: 8px; }
.steps > div::before { content: ''; position: absolute; left: -20px; top: 7px; width: 10px; height: 10px; border-radius: 50%; background: var(--brand); }
details > summary { cursor: pointer; }
.ol-list { display: grid; gap: 8px; }
.ol-item { background: var(--panel); border: 1px solid var(--line); border-radius: 10px; padding: 10px 12px; }
.ol-top { display: flex; align-items: center; gap: 8px; }
.ol-ops { display: flex; gap: 8px; margin-top: 8px; }
.ol-text { white-space: pre-wrap; word-break: break-word; margin-top: 6px; }
.ol-text.clamp { display: -webkit-box; -webkit-line-clamp: 3; -webkit-box-orient: vertical; overflow: hidden; }
td .ol-text { margin-top: 0; }
.ol-more { margin-top: 4px; padding: 0; border: 0; background: none; color: var(--brand); font: inherit; font-size: 12px; cursor: pointer; }
.ol-more:disabled { opacity: .6; cursor: default; }
.ol-more:hover:not(:disabled) { text-decoration: underline; }
.ol-ops .btn { flex: 1; }
.ol-caret { margin-left: auto; color: var(--muted); transition: transform .15s; transform: rotate(-90deg); }
.ol-caret.on { transform: none; }
.ol-vol-head.tap { cursor: pointer; }
@media (max-width: 767px) {
  .ol-head .muted.small { flex: 1 1 100%; }
  .ol-vol-ops { width: 100%; margin-left: 0 !important; }
  .ol-vol-ops .btn { flex: 1; }
  details > summary { padding: 4px 0; line-height: 1.6; }
  .ol-det { margin-left: 4px !important; }
  .ol-det details { margin-left: 8px !important; }
  .ol-det details > div { margin-left: 10px !important; padding: 4px 0; }
}
</style>
