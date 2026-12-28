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

interface TItem { id: string; group: string; kind: 'event' | 'realm' | 'death'; content: string; start: number; chapter_no: number; book: string; role?: string }
interface TData { groups: { id: string; content: string }[]; items: TItem[]; axis: { pos: number; book: string; book_name: string; no: number; world_year: number | null }[] }

const route = useRoute()
const router = useRouter()
const world = useWorldStore()
const w = computed(() => route.params.world as string)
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
  if (!d || !d.groups.length || !el.value) return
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
onBeforeUnmount(() => tl?.destroy())
const realmLegend = computed(() => [...new Set((data.value?.items ?? []).filter((x) => x.kind === 'realm').map((x) => x.content.split('→').pop()!.trim()))])
</script>

<template>
  <div>
    <div class="row" style="margin-bottom: 10px">
      <h2 style="margin: 0">人物时间线</h2>
      <label class="small"><input v-model="allBooks" type="checkbox" /> 所有书（默认只看《{{ world.book?.name ?? '当前书' }}》）</label>
      <span class="muted small">横轴：章节叙事序。色带：境界。✝：死亡。方块：事件。滚轮缩放、拖动平移，双击人物行进入详情</span>
    </div>
    <div v-if="err" class="banner err">{{ err }}</div>
    <LoadingSkeleton v-if="loading" :rows="6" />
    <EmptyState v-else-if="!data || !data.groups.length" title="时间线上还没有人物" hint="给人物记录「状态变化」（境界、存活）或「经历」后，这里会出现色带和事件。" />
    <template v-else>
      <div class="card" style="padding: 6px; height: calc(100vh - 250px); min-height: 360px"><div ref="el" style="height: 100%" /></div>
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
