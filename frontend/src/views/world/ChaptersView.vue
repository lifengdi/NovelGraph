<script setup lang="ts">
import USelect from '@/components/ui/USelect.vue'
// 章节列表：按书、卷分组；对照 demo/app5.js newChapter()、app3.js loadCh() 的章节下拉、app8.js written()。
// 卷来自 GET /outline，章节来自 GET /chapters；点击进入章节编辑；新建（可插入）与删除（If-Match + shift）。
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useMessage } from 'naive-ui'
import { api, ConflictError } from '@/api/client'
import { useWorldStore } from '@/stores/world'
import { useCan } from '@/composables/useCan'
import EmptyState from '@/components/EmptyState.vue'
import LoadingSkeleton from '@/components/LoadingSkeleton.vue'
import ConfirmDialog from '@/components/ConfirmDialog.vue'
import ChapterCreateModal from '@/components/fb/ChapterCreateModal.vue'
import { useViewport } from '@/composables/useViewport'
import { cn, errText, fmtWords, inRange, rangeText } from '@/components/fb/util'

interface Ch {
  id: string; book_id: string; no: number; title: string | null; outline: string | null; hook: string | null
  word_count: number | null; target_words: number | null; has_body: boolean; version: number
}
interface Vol { id: string; name: string; seq: number; range: (number | null)[]; goal?: string | null }
interface BookNode { id: string; name: string; volumes: Vol[] }

const route = useRoute()
const router = useRouter()
const world = useWorldStore()
const { write: canWrite } = useCan()
const msg = useMessage()
const { isPhone } = useViewport()
const w = computed(() => route.params.world as string)

const sel = ref<string>('') // '' = 全部书
const chapters = ref<Ch[]>([])
const tree = ref<BookNode[]>([])
const loading = ref(true)
const error = ref('')
const showNew = ref(false)
const delTarget = ref<Ch | null>(null)
const showDel = ref(false)
const busy = ref(false)

async function load() {
  loading.value = true
  error.value = ''
  try {
    const q = sel.value ? { book: sel.value } : undefined
    const [cs, tr] = await Promise.all([
      api.get<Ch[]>(`/worlds/${w.value}/chapters`, { query: q }),
      api.get<BookNode[]>(`/worlds/${w.value}/outline`, { query: q }),
    ])
    chapters.value = cs
    tree.value = tr
  } catch (e) {
    error.value = errText(e)
  } finally {
    loading.value = false
  }
}
onMounted(() => {
  sel.value = world.bookId ?? ''
  void load()
})
watch(sel, load)
watch(w, () => {
  sel.value = world.bookId ?? ''
  void load()
})

interface Group { key: string; title: string; sub: string; rows: Ch[] }
interface BookGroup { id: string; name: string; groups: Group[]; total: number; words: number; written: number }
const bookGroups = computed<BookGroup[]>(() => {
  const books = sel.value ? world.books.filter((b) => b.id === sel.value) : world.books
  return books.map((b) => {
    const rows = chapters.value.filter((c) => c.book_id === b.id)
    const vols = tree.value.find((t) => t.id === b.id)?.volumes ?? []
    const used = new Set<string>()
    const groups: Group[] = vols.map((v, i) => {
      const r = rows.filter((c) => inRange(v.range, c.no))
      r.forEach((c) => used.add(c.id))
      return { key: v.id, title: `第${cn(i)}卷 · ${v.name}`, sub: rangeText(v.range) + (v.goal ? ' · ' + v.goal : ''), rows: r }
    })
    const loose = rows.filter((c) => !used.has(c.id))
    if (loose.length) groups.push({ key: 'loose', title: vols.length ? '未分卷' : '全部章节', sub: '', rows: loose })
    return { id: b.id, name: b.name, groups, total: rows.length, words: rows.reduce((s, c) => s + (c.word_count ?? 0), 0), written: rows.filter((c) => c.has_body).length }
  })
})
const nextNo = computed(() => Math.max(0, ...chapters.value.filter((c) => !sel.value || c.book_id === sel.value).map((c) => c.no)) + 1)

const open = (c: Ch) => router.push({ name: 'chapter-editor', params: { world: w.value, id: c.id } })
const pct = (c: Ch) => (c.target_words ? Math.min(100, Math.round(((c.word_count ?? 0) / c.target_words) * 100)) : 0)

function askDelete(c: Ch) {
  delTarget.value = c
  showDel.value = true
}
async function doDelete() {
  const c = delTarget.value
  if (!c) return
  busy.value = true
  try {
    await api.del(`/worlds/${w.value}/chapters/${c.id}`, { query: { shift: true }, version: c.version })
    msg.success(`已删除第 ${c.no} 章（后面的章节章号已前移），可在回收站恢复`)
    showDel.value = false
    await load()
  } catch (e) {
    if (e instanceof ConflictError) {
      showDel.value = false
      await load()
    } else msg.error('删除失败：' + errText(e))
  } finally {
    busy.value = false
  }
}
const onCreated = async (id: string) => {
  await load()
  void id
}
</script>

<template>
  <div>
    <div class="row ch-head" style="margin-bottom: 12px">
      <h2 style="margin: 0">章节列表</h2>
      <USelect v-model="sel" inline aria-label="选择书">
        <option value="">全部书</option>
        <option v-for="b in world.books" :key="b.id" :value="b.id">{{ b.name }}</option>
      </USelect>
      <span class="muted small">共 {{ chapters.length }} 章 · {{ fmtWords(chapters.reduce((s, c) => s + (c.word_count ?? 0), 0)) }} 字</span>
      <button v-if="canWrite" class="btn sm pri" style="margin-left: auto" @click="showNew = true">＋ 新建章节</button>
    </div>

    <LoadingSkeleton v-if="loading" :rows="6" />
    <div v-else-if="error" class="banner err">加载失败：{{ error }} <button class="btn sm" @click="load">重试</button></div>
    <EmptyState v-else-if="!world.books.length" title="还没有书" hint="先在顶栏新建一本书，再来添加章节" />
    <template v-else>
      <div v-for="b in bookGroups" :key="b.id" style="margin-bottom: 18px">
        <div class="row" style="margin-bottom: 6px">
          <h3 style="margin: 0">📕 {{ b.name }}</h3>
          <span class="muted small">{{ b.total }} 章 · 已写 {{ b.written }} 章 · {{ fmtWords(b.words) }} 字</span>
        </div>
        <EmptyState v-if="!b.total" title="这本书还没有章节" hint="可以直接新建章节，或到大纲页先写章纲">
          <button v-if="canWrite" class="btn pri" @click="showNew = true">＋ 新建章节</button>
        </EmptyState>
        <div v-for="g in b.groups" :key="g.key" class="card" style="margin-bottom: 10px; padding: 0">
          <div class="row" style="padding: 10px 14px; background: var(--panel2); border-radius: 10px 10px 0 0">
            <b>{{ g.title }}</b><span class="muted small">{{ g.sub }}</span><span class="muted small" style="margin-left: auto">{{ g.rows.length }} 章</span>
          </div>
          <!-- 手机：卡片列表 -->
          <div v-if="isPhone" class="ch-cards">
            <div v-for="c in g.rows" :key="c.id" class="ch-card" @click="open(c)">
              <div class="ch-card-top">
                <span class="ch-no">第 {{ c.no }} 章</span>
                <b class="ch-title">{{ c.title || '（未命名）' }}</b>
                <span class="pill" :class="c.has_body ? 'p-ok' : 'p-warn'">{{ c.has_body ? '已写' : '未写' }}</span>
              </div>
              <div v-if="c.outline" class="small ch-outline">{{ c.outline }}</div>
              <div v-if="c.hook" class="small muted ch-outline">钩子：{{ c.hook }}</div>
              <div class="small muted" style="margin-top: 6px">{{ c.word_count ?? 0 }} / {{ c.target_words ?? '—' }} 字</div>
              <div v-if="c.target_words" class="ch-bar"><div :style="{ width: pct(c) + '%' }" /></div>
              <div v-if="canWrite" class="ch-ops" @click.stop>
                <button class="btn sm" @click="open(c)">编辑</button>
                <button class="btn sm" style="color: var(--err)" @click="askDelete(c)">删除</button>
              </div>
            </div>
          </div>
          <table v-else>
            <thead>
              <tr><th style="width: 80px">章号</th><th style="width: 180px">标题</th><th style="width: 150px">字数 / 目标</th><th style="width: 80px">状态</th><th>章纲摘要</th><th v-if="canWrite" style="width: 120px" /></tr>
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
                <td class="small">{{ c.outline || '—' }}<div v-if="c.hook" class="muted">钩子：{{ c.hook }}</div></td>
                <td v-if="canWrite" @click.stop>
                  <div class="row" style="gap: 6px">
                    <button class="btn sm" @click="open(c)">编辑</button>
                    <button class="btn sm" style="color: var(--err)" @click="askDelete(c)">删除</button>
                  </div>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </template>

    <ChapterCreateModal v-model:show="showNew" :world-id="w" :books="world.books" :book-id="sel || world.bookId" :next-no="nextNo" @saved="onCreated" />
    <ConfirmDialog v-model:show="showDel" title="删除这一章？" :content="delTarget ? `第 ${delTarget.no} 章「${delTarget.title ?? ''}」${delTarget.has_body ? '已有正文，' : ''}会进入回收站，后面的章节章号自动前移一位。` : ''" ok-text="删除" danger :loading="busy" @ok="doDelete" />
  </div>
</template>

<style scoped>
.ch-cards { padding: 8px; display: grid; gap: 8px; }
.ch-card { border: 1px solid var(--line); border-radius: 10px; padding: 10px 12px; background: var(--panel); cursor: pointer; }
.ch-card:active { background: var(--panel2); }
.ch-card-top { display: flex; align-items: center; gap: 8px; }
.ch-no { color: var(--muted); font-size: 12px; white-space: nowrap; }
.ch-title { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.ch-outline { margin-top: 6px; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
.ch-bar { background: var(--line); border-radius: 4px; height: 4px; margin-top: 4px; }
.ch-bar > div { background: var(--brand); height: 4px; border-radius: 4px; }
.ch-ops { display: flex; gap: 8px; margin-top: 8px; }
.ch-ops .btn { flex: 1; }
@media (max-width: 767px) {
  .ch-head > .btn { margin-left: 0 !important; flex: 1 1 100%; }
}
</style>
