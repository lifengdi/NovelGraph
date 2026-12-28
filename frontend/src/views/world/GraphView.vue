<script setup lang="ts">
/* eslint-disable @typescript-eslint/no-explicit-any */
// 关系图：AntV G6 5 d3-force 力导向。对照 demo/app1.js drawGraph()/showNode()、app5.js newRelation()。
// 数据：POST /graph/neighbors（1/2/3 跳）、GET /graph/overview（全部；超过阈值时按社区聚合成簇节点，点簇展开）、POST /graph/path（最短路径）。
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Graph } from '@antv/g6'
import { api, ApiError } from '@/api/client'
import { useWorldStore } from '@/stores/world'
import { useCan } from '@/composables/useCan'
import { useUiStore } from '@/stores/ui'
import EntityPicker from '@/components/EntityPicker.vue'
import RelationFormModal from '@/components/entity/RelationFormModal.vue'
import { loadChapters } from '@/components/entity/chapters'
import { chapText, errText, useSchemaStore } from '@/components/entity/schemaStore'

interface GNode { id: string; type: string; name: string; color: string; depth?: number; size?: number; members?: string[] }
interface GEdge { id: string; src: string; dst: string; type: string; count?: number; chapters?: (number | null)[] | null }
interface Sub { nodes: GNode[]; edges: GEdge[]; truncated?: boolean; clustered?: boolean }
interface Info {
  entity: { id: string; name: string; type: string; summary: string | null }
  state: Record<string, unknown>
  relations: { id: string; type: string; chapters: (number | null)[] | null; other_id: string; other_name: string; direction: 'in' | 'out' }[]
}

const route = useRoute()
const router = useRouter()
const world = useWorldStore()
const { write: canWrite } = useCan()
const ui = useUiStore()
const sch = useSchemaStore()
const w = computed(() => route.params.world as string)

const center = ref<string | null>((route.query.center as string) || null)
const centerName = ref('')
const depth = ref(2) // 99 = 全部
const relType = ref('')
const useSlice = ref(true)
const ch = ref(1)
const maxCh = ref(100)
const nodes = ref<GNode[]>([])
const edges = ref<GEdge[]>([])
const truncated = ref(false)
const clustered = ref(false)
const loading = ref(false)
const err = ref('')
const sel = ref<Info | null>(null)
const selId = ref<string | null>(null)
const showRel = ref(false)
const pathTarget = ref<string | null>(null)
const pathRes = ref<{ found: boolean; length?: number; nodes: GNode[]; edges: GEdge[] } | null>(null)
const pathEdgeIds = computed(() => new Set(pathRes.value?.edges.map((e) => e.id)))
const el = ref<HTMLDivElement>()
let graph: Graph | null = null
let seq = 0

const slice = computed(() => (world.bookId && useSlice.value ? { book: world.bookId, chapter_no: ch.value } : {}))

async function fetchData() {
  const my = ++seq
  loading.value = true
  err.value = ''
  pathRes.value = null
  try {
    let r: Sub
    if (depth.value === 99) {
      r = await api.get<Sub>(`/worlds/${w.value}/graph/overview`, { query: { book: slice.value.book, chapter: slice.value.chapter_no } })
      if (relType.value && !r.clustered) {
        r = { ...r, edges: r.edges.filter((e) => e.type === relType.value) }
      }
    } else {
      if (!center.value) return
      r = await api.post<Sub>(`/worlds/${w.value}/graph/neighbors`, { start: center.value, depth: depth.value, types: relType.value ? [relType.value] : null, ...slice.value })
    }
    if (my !== seq) return
    nodes.value = r.nodes
    edges.value = r.edges
    truncated.value = !!r.truncated
    clustered.value = !!r.clustered
    if (center.value) centerName.value = r.nodes.find((n) => n.id === center.value)?.name ?? centerName.value
    await nextTick()
    draw()
  } catch (e) {
    if (my !== seq) return
    nodes.value = edges.value = []
    err.value = e instanceof ApiError && e.status === 404 ? '这个设定不存在，或在所选章节还没有出场。' : errText(e)
    graph?.clear()
  } finally {
    if (my === seq) loading.value = false
  }
}

function draw() {
  if (!el.value) return
  const labelFill = ui.dark ? '#e5e7eb' : '#111827'
  const gn = nodes.value.map((n) => ({
    id: n.id,
    data: { ...n },
    style: {
      size: n.type === 'cluster' ? 30 + Math.min(40, (n.size ?? 1) * 1.5) : n.id === center.value ? 34 : 24,
      fill: n.type === 'cluster' ? '#94a3b8' : n.color,
      stroke: pathRes.value?.nodes.some((p) => p.id === n.id) ? '#e11d48' : '#fff',
      lineWidth: pathRes.value?.nodes.some((p) => p.id === n.id) ? 4 : 2,
      labelText: n.name,
      labelFill,
      labelFontSize: 12,
      labelFontWeight: n.id === center.value ? 700 : 400,
      labelPlacement: 'bottom',
      cursor: 'pointer',
    },
  }))
  const ge = edges.value.map((e) => {
    const sym = e.type === 'cluster' || sch.isSym(e.type)
    const c = e.type === 'cluster' ? '#94a3b8' : sch.relColor(e.type)
    const onPath = pathEdgeIds.value.has(e.id)
    return {
      id: e.id, source: e.src, target: e.dst, data: e,
      style: {
        stroke: onPath ? '#e11d48' : c, lineWidth: onPath ? 3 : e.type === 'cluster' ? Math.min(6, 1 + (e.count ?? 1) / 5) : 1.6, lineDash: sym && e.type !== 'cluster' ? [5, 3] : undefined,
        endArrow: !sym, labelText: e.type === 'cluster' ? `${e.count} 条` : e.type, labelFill: c, labelFontSize: 11, labelBackground: true,
        labelBackgroundFill: ui.dark ? '#16202b' : '#ffffff', labelBackgroundOpacity: 0.85,
      },
    }
  })
  if (!graph) {
    graph = new Graph({
      container: el.value,
      autoFit: 'view',
      data: { nodes: gn, edges: ge },
      layout: { type: 'd3-force', link: { distance: 130 }, collide: { radius: 40 }, manyBody: { strength: -380 }, center: {} },
      behaviors: ['drag-canvas', 'zoom-canvas', 'drag-element'],
    } as never)
    graph.on('node:click', (ev: any) => void onNode(ev.target.id, false))
    graph.on('node:dblclick', (ev: any) => void onNode(ev.target.id, true))
    void graph.render()
  } else {
    graph.setData({ nodes: gn, edges: ge } as never)
    void graph.render()
  }
}

async function onNode(id: string, dbl: boolean) {
  const n = nodes.value.find((x) => x.id === id)
  if (!n) return
  if (n.type === 'cluster') return void expandCluster(n)
  if (dbl) return setCenter(id)
  selId.value = id
  try {
    sel.value = await api.get<Info>(`/worlds/${w.value}/entities/${id}`, { query: { book: world.bookId ?? undefined, chapter: world.bookId && useSlice.value ? ch.value : undefined } })
  } catch {
    sel.value = null
  }
}
/** 簇节点展开：取簇里度数最高的成员（members[0]）的 2 跳邻域并入当前图，去掉簇节点。 */
async function expandCluster(c: GNode) {
  const start = c.members?.[0]
  if (!start) return
  try {
    const r = await api.post<Sub>(`/worlds/${w.value}/graph/neighbors`, { start, depth: 2, ...slice.value })
    const have = new Set(nodes.value.map((x) => x.id))
    nodes.value = [...nodes.value.filter((x) => x.id !== c.id), ...r.nodes.filter((x) => !have.has(x.id))]
    const ids = new Set(nodes.value.map((x) => x.id))
    const eh = new Set(edges.value.map((x) => x.id))
    edges.value = [...edges.value.filter((e) => e.src !== c.id && e.dst !== c.id), ...r.edges.filter((e) => !eh.has(e.id) && ids.has(e.src) && ids.has(e.dst))]
    draw()
  } catch (e) {
    err.value = errText(e)
  }
}
function setCenter(id: string) {
  center.value = id
  if (depth.value === 99) depth.value = 2
  centerName.value = nodes.value.find((n) => n.id === id)?.name ?? ''
  void router.replace({ query: { ...route.query, center: id } })
  void onNode(id, false)
  void fetchData()
}
async function findPath() {
  if (!center.value || !pathTarget.value) return
  try {
    const r = await api.post<NonNullable<typeof pathRes.value> & { truncated?: boolean }>(`/worlds/${w.value}/graph/path`, { src: center.value, dst: pathTarget.value, ...slice.value })
    pathRes.value = r
    if (r.found) {
      const have = new Set(nodes.value.map((x) => x.id))
      nodes.value = [...nodes.value, ...r.nodes.filter((x) => !have.has(x.id))]
      const eh = new Set(edges.value.map((x) => x.id))
      edges.value = [...edges.value, ...r.edges.filter((x) => !eh.has(x.id))]
      draw()
    }
  } catch (e) {
    err.value = errText(e)
  }
}
const pathText = computed(() => pathRes.value?.nodes.map((n) => n.name).join(' → '))

onMounted(async () => {
  await sch.load(w.value)
  if (world.bookId) {
    const cs = await loadChapters(w.value, world.bookId)
    maxCh.value = Math.max(1, ...cs.map((c) => c.no))
    ch.value = maxCh.value
  } else useSlice.value = false
  if (!center.value) {
    const top = await api.get<{ nodes: { id: string; name: string }[] }>(`/worlds/${w.value}/graph/centrality`, { query: { limit: 1, book: world.bookId ?? undefined, chapter: world.bookId ? ch.value : undefined } }).catch(() => null)
    center.value = top?.nodes[0]?.id ?? null
    centerName.value = top?.nodes[0]?.name ?? ''
  }
  if (center.value) {
    await fetchData()
    void onNode(center.value, false)
  }
})
let t: number | undefined
watch(ch, () => {
  window.clearTimeout(t)
  t = window.setTimeout(fetchData, 250)
})
watch([depth, relType, useSlice, () => world.bookId], fetchData)
watch(() => ui.dark, draw)
onBeforeUnmount(() => {
  graph?.destroy()
  graph = null
})
const rels = computed(() => sel.value?.relations ?? [])
</script>

<template>
  <div>
    <div class="row" style="margin-bottom: 12px; gap: 14px">
      <span><b>时间切片</b> <label class="small"><input v-model="useSlice" type="checkbox" :disabled="!world.bookId" /> 按章节</label></span>
      <span v-if="useSlice">第 <input v-model.number="ch" type="range" min="1" :max="maxCh" style="width: 240px; vertical-align: middle" aria-label="章节" /> <b>{{ ch }}</b> 章</span>
      <span class="row" style="gap: 6px"><b>中心</b>
        <span v-if="center" class="tag" style="margin: 0">{{ centerName || center.slice(0, 6) }}</span>
        <div style="width: 180px"><EntityPicker :model-value="null" :world-id="w" placeholder="换一个中心…" @pick="(h) => setCenter(h.id)" /></div>
      </span>
      <span><b>范围</b>
        <select v-model.number="depth" class="input" style="width: 90px"><option :value="1">1 跳</option><option :value="2">2 跳</option><option :value="3">3 跳</option><option :value="99">全部</option></select>
      </span>
      <span><b>关系</b>
        <select v-model="relType" class="input" style="width: 120px"><option value="">全部类型</option><option v-for="r in sch.relTypes" :key="r.name" :value="r.name">{{ r.name }}</option></select>
      </span>
      <button v-if="canWrite" class="btn sm pri" @click="showRel = true">＋ 新建关系</button>
      <span class="muted small">点节点看详情；双击节点设为中心；可拖动、滚轮缩放</span>
    </div>
    <div class="row" style="margin-bottom: 10px; gap: 8px">
      <b>最短路径</b> 从「{{ centerName }}」到
      <div style="width: 200px"><EntityPicker v-model="pathTarget" :world-id="w" placeholder="选择终点" /></div>
      <button class="btn sm" :disabled="!pathTarget || !center" @click="findPath">查找</button>
      <span v-if="pathRes && pathRes.found" class="small">共 {{ pathRes.length }} 步：{{ pathText }}</span>
      <span v-else-if="pathRes" class="small muted">在 3 跳范围内没有找到路径（可以换章节或放宽关系类型）</span>
    </div>
    <div v-if="truncated" class="banner">图太大，只显示了一部分节点。缩小范围（减少跳数）、选一种关系类型，或换一个中心再看。</div>
    <div v-if="clustered" class="banner" style="background: var(--infobg); color: var(--info)">世界很大，已按社区聚合成簇；点灰色的簇节点展开它。</div>
    <div v-if="err" class="banner err">{{ err }}</div>
    <div class="card" style="position: relative; padding: 0; height: calc(100vh - 290px); min-height: 440px; overflow: hidden">
      <div ref="el" style="width: 100%; height: 100%" />
      <div v-if="loading" class="muted" style="position: absolute; left: 14px; top: 10px">加载中…</div>
      <div v-else-if="center && !nodes.length && !err" class="muted" style="position: absolute; left: 40px; top: 60px">没有可显示的节点。</div>
      <div v-if="!center && !loading" class="placeholder" style="position: absolute; inset: 0">还没有设定。先在设定库里新建人物、地点等。</div>
      <div class="card" style="position: absolute; right: 12px; top: 12px; width: 260px; padding: 12px; font-size: 13px; max-height: calc(100% - 24px); overflow: auto; box-shadow: var(--shadow)">
        <template v-if="sel">
          <div class="row"><b style="font-size: 15px">{{ sel.entity.name }}</b><span class="tag" :style="{ background: sch.color(sel.entity.type), color: '#fff', margin: 0 }">{{ sel.entity.type }}</span></div>
          <div class="muted small">{{ sel.entity.summary }}</div>
          <div v-if="Object.keys(sel.state).length" class="small" style="margin-top: 6px"><div v-for="(v, k) in sel.state" :key="k"><span class="muted">{{ k }}</span> {{ v }}</div></div>
          <div class="small" style="margin-top: 6px">
            <div v-for="r in rels" :key="r.id">{{ r.type }} · {{ r.other_name }} <span class="muted">({{ chapText(r.chapters) }})</span></div>
            <span v-if="!rels.length" class="muted">{{ useSlice ? `第 ${ch} 章时无关系` : '无关系' }}</span>
          </div>
          <div class="row" style="margin-top: 8px">
            <button class="btn sm pri" @click="setCenter(sel.entity.id)">以它为中心</button>
            <button class="btn sm" @click="router.push({ name: 'entity-detail', params: { world: w, id: sel.entity.id } })">打开详情</button>
          </div>
        </template>
        <template v-else><b>点一个节点</b><div class="muted small">这里显示它在当前章节的关系</div></template>
      </div>
      <div style="position: absolute; left: 12px; bottom: 12px; background: var(--panel); border: 1px solid var(--line); border-radius: 8px; padding: 6px 10px; font-size: 12px; max-width: 70%">
        <span v-for="g in sch.schemas" :key="g.type_name" style="margin-right: 8px"><span class="dot" :style="{ background: sch.color(g.type_name) }" /> {{ g.type_name }}</span>
        <span class="muted">虚线 = 双向</span>
      </div>
    </div>
    <RelationFormModal v-model:show="showRel" :world-id="w" :src="selId && sel ? { id: sel.entity.id, name: sel.entity.name } : center ? { id: center, name: centerName } : null" :chapter="useSlice ? ch : null" @saved="fetchData" />
  </div>
</template>
