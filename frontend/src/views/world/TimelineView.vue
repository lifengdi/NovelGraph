<script setup lang="ts">
// 时间线：vis-timeline，纵轴人物、横轴叙事序（章节序号），境界色带、死亡标记。对照 demo/app2.js timeline() 与 index.html #p-timeline。
// 数据 GET /worlds/{w}/timeline?book=：groups = 人物；items.kind = event | realm | death；axis = 章节序。
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import { DataSet } from 'vis-data/standalone'
import { Timeline } from 'vis-timeline/standalone'
import 'vis-timeline/styles/vis-timeline-graph2d.min.css'
import { api } from '@/api/client'
import { useWorldStore } from '@/stores/world'
import EmptyState from '@/components/EmptyState.vue'
import LoadingSkeleton from '@/components/LoadingSkeleton.vue'
import { errText } from '@/components/entity/schemaStore'
import { useViewport } from '@/composables/useViewport'

interface TItem { id: string; group: string; kind: 'event' | 'realm' | 'death'; content: string; start: number; chapter_no: number; book: string; role?: string }
interface TData { groups: { id: string; content: string }[]; items: TItem[]; axis: { pos: number; book: string; book_name: string; no: number; world_year: number | null }[] }

const route = useRoute()
const router = useRouter()
const world = useWorldStore()
const w = computed(() => route.params.world as string)
const { isPhone } = useViewport()
const openLanes = ref<Set<string>>(new Set())
const allBooks = ref(false)
const data = ref<TData | null>(null)
const loading = ref(true)
const err = ref('')
const el = ref<HTMLDivElement>()
let tl: Timeline | null = null

// 章节序 n → 日期（1 章 = 1 天），坐标刻度再翻译回"第 n 章"
const DAY = 86400000
const BASE = Date.UTC(2000, 0, 1)
const toDate = (n: number) => new Date(BASE + n * DAY)
const toNo = (d: { valueOf(): number }) => Math.round((d.valueOf() - BASE) / DAY)

const PALETTE = ['#64748b', '#0891b2', '#0284c7', '#2f6f5e', '#b45309', '#7c3aed', '#be123c', '#db2777', '#4f46e5', '#65a30d']
const realmColor = (name: string) => {
  const n = name.split('→').pop()!.trim()
  let h = 0
  for (const c of n) h = (h * 31 + c.charCodeAt(0)) >>> 0
  return PALETTE[h % PALETTE.length]
}

async function load() {
  loading.value = true
  err.value = ''
  try {
    data.value = await api.get<TData>(`/worlds/${w.value}/timeline`, { query: { book: allBooks.value ? undefined : world.bookId ?? undefined } })
  } catch (e) {
    err.value = errText(e)
  } finally {
    loading.value = false
  }
  await nextTick()
  render()
}

function render() {
  tl?.destroy()
  tl = null
  const d = data.value
  if (isPhone.value || !d || !d.groups.length || !el.value) return
  const last = Math.max(...d.axis.map((a) => a.pos), 1) + 1
  const items: Record<string, unknown>[] = []
  const byGroup = new Map<string, TItem[]>()
  for (const it of d.items) byGroup.set(it.group, [...(byGroup.get(it.group) ?? []), it])
  for (const [g, list] of byGroup) {
    const death = list.find((x) => x.kind === 'death')
    const realms = list.filter((x) => x.kind === 'realm').sort((a, b) => a.start - b.start)
    realms.forEach((r, i) => {
      const end = Math.min(realms[i + 1]?.start ?? last, death?.start ?? last)
      if (end <= r.start) return
      const name = r.content.split('→').pop()!.trim()
      items.push({ id: r.id, group: g, type: 'range', start: toDate(r.start), end: toDate(end), content: name, title: `${r.content}（第 ${r.chapter_no} 章起）`, style: `background:${realmColor(name)};color:#fff;border:0;border-radius:4px;opacity:.9`, className: 'ng-realm' })
    })
    for (const it of list) {
      if (it.kind === 'death') items.push({ id: it.id, group: g, type: 'point', start: toDate(it.start), content: '✝', title: `第 ${it.chapter_no} 章 死亡`, className: 'ng-death' })
      if (it.kind === 'event') items.push({ id: it.id, group: g, type: 'box', start: toDate(it.start), content: it.content, title: `第 ${it.chapter_no} 章 · ${it.content}${it.role ? `（${it.role}）` : ''}`, className: 'ng-event' })
    }
  }
  const book = new Map(d.axis.map((a) => [a.pos, a]))
  tl = new Timeline(el.value, new DataSet(items as never), new DataSet(d.groups as never), {
    stack: false,
    timeAxis: { scale: 'day', step: 5 },
    stackSubgroups: false,
    groupOrder: 'content',
    start: toDate(0),
    end: toDate(Math.min(last, 60)),
    min: toDate(-2),
    max: toDate(last + 3),
    zoomMin: DAY * 5,
    zoomMax: DAY * (last + 10),
    height: '100%',
    showCurrentTime: false,
    orientation: { axis: 'top' },
    format: {
      minorLabels: ((date: Date) => `${toNo(date)}`) as never,
      majorLabels: ((date: Date) => { const a = book.get(toNo(date)); return a ? `《${a.book_name}》` : '' }) as never,
    },
    tooltip: { followMouse: true },
  } as never)
  tl.on('doubleClick', (p: { item?: string | null; group?: string | null }) => {
    if (p.group) void router.push({ name: 'entity-detail', params: { world: w.value, id: String(p.group) } })
  })
}

onMounted(load)
watch([() => world.bookId, allBooks], load)
// 手机用纵向列表，横竖屏/窗口跨过断点时切换
watch(isPhone, async () => { await nextTick(); render() })
onBeforeUnmount(() => tl?.destroy())
// 手机的纵向列表：每个人物一张可展开的卡，按章节序列出境界变化、事件、死亡
const lanes = computed(() => {
  const d = data.value
  if (!d) return []
  return d.groups.map((g) => {
    const list = d.items.filter((x) => x.group === g.id).sort((a, b) => a.start - b.start)
    const realms = list.filter((x) => x.kind === 'realm')
    return { id: g.id, name: g.content.replace(/<[^>]+>/g, ''), list, now: realms.length ? realms[realms.length - 1].content.split('→').pop()!.trim() : '', dead: list.some((x) => x.kind === 'death') }
  })
})
function toggleLane(id: string) {
  const s = new Set(openLanes.value)
  if (!s.delete(id)) s.add(id)
  openLanes.value = s
}
const realmLegend = computed(() => [...new Set((data.value?.items ?? []).filter((x) => x.kind === 'realm').map((x) => x.content.split('→').pop()!.trim()))])
</script>

<template>
  <div>
    <div class="row" style="margin-bottom: 10px">
      <h2 style="margin: 0">人物时间线</h2>
      <label class="small"><input v-model="allBooks" type="checkbox" /> 所有书（默认只看《{{ world.book?.name ?? '当前书' }}》）</label>
      <span v-if="!isPhone" class="muted small">横轴：章节叙事序。色带：境界。✝：死亡。方块：事件。滚轮缩放、拖动平移，双击人物行进入详情</span>
      <span v-else class="muted small">按人物纵向排列；点人物展开，按章节先后列出境界、事件和死亡</span>
    </div>
    <div v-if="err" class="banner err">{{ err }}</div>
    <LoadingSkeleton v-if="loading" :rows="6" />
    <EmptyState v-else-if="!data || !data.groups.length" title="时间线上还没有人物" hint="给人物记录「状态变化」（境界、存活）或「经历」后，这里会出现色带和事件。" />
    <div v-else-if="isPhone" class="tl-lanes">
      <div v-for="ln in lanes" :key="ln.id" class="card tl-lane">
        <button class="tl-lane-h" :aria-expanded="openLanes.has(ln.id)" @click="toggleLane(ln.id)">
          <span class="tl-caret" :class="{ on: openLanes.has(ln.id) }">▸</span>
          <b class="tl-name">{{ ln.name }}</b>
          <span v-if="ln.now" class="tl-realm" :style="{ background: realmColor(ln.now) }">{{ ln.now }}</span>
          <span v-if="ln.dead" class="tl-dead">✝</span>
          <span class="muted small tl-n">{{ ln.list.length }}</span>
        </button>
        <div v-if="openLanes.has(ln.id)" class="tl-body">
          <div v-for="it in ln.list" :key="it.id" class="tl-it" :class="it.kind">
            <span class="tl-ch">第 {{ it.chapter_no }} 章</span>
            <span v-if="it.kind === 'realm'" class="tl-realm" :style="{ background: realmColor(it.content) }">{{ it.content }}</span>
            <span v-else-if="it.kind === 'death'" class="tl-dead">✝ 死亡</span>
            <span v-else class="tl-ev">{{ it.content }}<span v-if="it.role" class="muted small"> · {{ it.role }}</span></span>
          </div>
          <div v-if="!ln.list.length" class="muted small">还没有记录</div>
          <button class="btn sm" style="margin-top: 8px" @click="router.push({ name: 'entity-detail', params: { world: w, id: ln.id } })">打开详情</button>
        </div>
      </div>
      <div class="small"><span v-for="r in realmLegend" :key="r" style="margin-right: 10px; white-space: nowrap"><span class="dot" :style="{ background: realmColor(r) }" /> {{ r }}</span></div>
    </div>
    <template v-else>
      <div class="card tl-box" style="padding: 6px"><div ref="el" style="height: 100%" /></div>
      <div class="small" style="margin-top: 8px"><span v-for="r in realmLegend" :key="r" style="margin-right: 10px"><span class="dot" :style="{ background: realmColor(r) }" /> {{ r }}</span></div>
    </template>
  </div>
</template>

<style>
.ng-event.vis-item { background: var(--panel); border-color: var(--brand); color: var(--text); font-size: 12px; }
.ng-death.vis-item { background: none; border: 0; color: var(--err); font-size: 18px; }
.vis-timeline { border-color: var(--line); background: var(--panel); color: var(--text); }
.vis-panel.vis-left, .vis-panel.vis-center, .vis-panel.vis-top { border-color: var(--line); }
.vis-label, .vis-time-axis .vis-text { color: var(--text); }
.vis-time-axis .vis-grid.vis-minor, .vis-time-axis .vis-grid.vis-major, .vis-foreground .vis-group { border-color: var(--line); }
</style>

<style scoped>
.tl-box { height: calc(100vh - 250px); min-height: 360px; }
.tl-lanes { display: grid; gap: 8px; }
.tl-lane { padding: 0; overflow: hidden; }
.tl-lane-h { display: flex; align-items: center; gap: 8px; width: 100%; min-height: 48px; padding: 8px 12px; border: 0; background: none; font: inherit; color: var(--text); text-align: left; cursor: pointer; }
.tl-caret { display: inline-block; color: var(--muted); transition: transform .15s; }
.tl-caret.on { transform: rotate(90deg); }
.tl-name { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.tl-n { flex: none; }
.tl-realm { display: inline-block; padding: 1px 8px; border-radius: 10px; color: #fff; font-size: 12px; white-space: nowrap; }
.tl-dead { color: var(--err); font-weight: 600; }
.tl-body { padding: 4px 12px 12px 22px; margin-left: 6px; border-top: 1px solid var(--line); }
.tl-it { position: relative; display: flex; gap: 8px; align-items: baseline; padding: 7px 0 7px 14px; border-left: 2px solid var(--line); font-size: 14px; }
.tl-it::before { content: ''; position: absolute; left: -5px; top: 14px; width: 8px; height: 8px; border-radius: 50%; background: var(--brand); }
.tl-it.realm::before { background: #0891b2; }
.tl-it.death::before { background: var(--err); }
.tl-ch { flex: none; width: 64px; font-size: 12px; color: var(--muted); }
.tl-ev { min-width: 0; overflow-wrap: anywhere; }
@media (max-width: 1199px) { .tl-box { height: calc(100dvh - 220px); } }
</style>
