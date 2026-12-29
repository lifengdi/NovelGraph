<script setup lang="ts">
import USelect from '@/components/ui/USelect.vue'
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
import { useViewport } from '@/composables/useViewport'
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
const { isPhone } = useViewport()
const showTools = ref(false) // 手机上筛选条默认收起
const w = computed(() => route.params.world as string)

const center = ref<string | null>((route.query.center as string) || null)
const centerName = ref('')
const depth = ref(1) // 99 = 全局总览
const relType = ref('')
const useSlice = ref(false) // 默认看全书；打开后按章节切片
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
let sheetAt = 0 // 触屏轻点后紧跟一个 DOM click，会落在刚出现的遮罩上，400ms 内忽略
const sheetOpen = ref(false) // 手机上节点详情是底部弹层，点节点才出现
const showRel = ref(false)
const pathTarget = ref<string | null>(null)
const pathRes = ref<{ found: boolean; length?: number; nodes: GNode[]; edges: GEdge[] } | null>(null)
const pathEdgeIds = computed(() => new Set(pathRes.value?.edges.map((e) => e.id)))
const el = ref<HTMLDivElement>()
let graph: Graph | null = null
let seq = 0

// 图内查找：只在当前已显示的节点里匹配名字，命中的保持原样，其余变淡
const findQ = ref('')
const findHits = computed(() => {
  const q = findQ.value.trim().toLowerCase()
  return q ? nodes.value.filter((n) => n.name.toLowerCase().includes(q)).map((n) => n.id) : []
})
function applyFind() {
  if (!graph) return
  const hit = new Set(findHits.value)
  const on = findQ.value.trim() !== ''
  const st: Record<string, string[]> = {}
  for (const n of nodes.value) st[n.id] = on && !hit.has(n.id) ? ['dim'] : on ? ['hit'] : []
  for (const e of edges.value) st[e.id] = on ? ['dim'] : []
  void graph.setElementState(st as never, false)
}
function findFocus() {
  const id = findHits.value[0]
  if (id && graph) void graph.focusElement(id, { duration: 300 } as never)
}
watch(findQ, applyFind)

// 不切片时仍限定当前书（含全局关系）；切片时再加章节
const slice = computed<{ book?: string; chapter_no?: number }>(() => (world.bookId ? { book: world.bookId, ...(useSlice.value ? { chapter_no: ch.value } : {}) } : {}))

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
    if (depth.value !== 99) {
      // 只保留"以中心为圆心"的范围内的边：至少一端在内圈（最外圈之间的横向关系不画）
      const d = new Map(r.nodes.map((n) => [n.id, n.depth ?? 0]))
      r.edges = r.edges.filter((e) => Math.min(d.get(e.src) ?? 9, d.get(e.dst) ?? 9) < depth.value)
    }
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
  const radial = depth.value !== 99 && !!center.value
  const gn = nodes.value.map((n) => {
    const isC = n.id === center.value
    const onPath = pathRes.value?.nodes.some((p) => p.id === n.id)
    const dep = n.depth ?? 0
    return {
      id: n.id,
      data: { ...n },
      style: {
        size: n.type === 'cluster' ? 30 + Math.min(40, (n.size ?? 1) * 1.5) : isC ? 46 : dep <= 1 ? 28 : 22,
        fill: n.type === 'cluster' ? '#94a3b8' : n.color,
        fillOpacity: radial && dep >= 2 ? 0.75 : 1,
        stroke: onPath ? '#e11d48' : isC ? n.color : ui.dark ? '#16202b' : '#fff',
        lineWidth: onPath ? 4 : isC ? 3 : 2,
        halo: isC, haloStroke: n.color, haloLineWidth: 14, haloStrokeOpacity: 0.18,
        shadowColor: 'rgba(15,23,42,.18)', shadowBlur: isC ? 12 : 4,
        labelText: n.name,
        labelFill,
        labelFontSize: isC ? 14 : 12,
        labelFontWeight: isC ? 700 : 400,
        labelPlacement: 'bottom',
        labelBackground: true, labelBackgroundFill: ui.dark ? '#0f1720' : '#ffffff', labelBackgroundOpacity: 0.7, labelBackgroundRadius: 4,
        cursor: 'pointer',
      },
    }
  })
  const ge = edges.value.map((e) => {
    const sym = e.type === 'cluster' || sch.isSym(e.type)
    const c = e.type === 'cluster' ? '#94a3b8' : sch.relColor(e.type)
    const onPath = pathEdgeIds.value.has(e.id)
    return {
      id: e.id, source: e.src, target: e.dst, data: e,
      style: {
        stroke: onPath ? '#e11d48' : c, strokeOpacity: e.src === center.value || e.dst === center.value || onPath ? 1 : 0.55,
        lineWidth: onPath ? 3 : e.type === 'cluster' ? Math.min(6, 1 + (e.count ?? 1) / 5) : e.src === center.value || e.dst === center.value ? 2 : 1.3,
        lineDash: sym && e.type !== 'cluster' ? [5, 3] : undefined,
        endArrow: !sym, labelText: e.type === 'cluster' ? `${e.count} 条` : e.type, labelFill: c, labelFontSize: 11, labelBackground: true,
        labelBackgroundFill: ui.dark ? '#16202b' : '#ffffff', labelBackgroundOpacity: 0.85,
      },
    }
  })
  // 以中心为圆心的径向布局：1 跳在第一圈、2 跳在第二圈……；全局总览用力导向
  const layout = radial
    ? { type: 'radial', focusNode: center.value, unitRadius: Math.max(150, Math.min(260, 60 + gn.length * 6)), linkDistance: 200, preventOverlap: true, nodeSize: 56, nodeSpacing: 18, strictRadial: false, maxPreventOverlapIteration: 400 }
    : { type: 'd3-force', link: { distance: 130 }, collide: { radius: 40 }, manyBody: { strength: -380 }, center: {} }
  if (!graph) {
    graph = new Graph({
      container: el.value,
      autoFit: 'center',
      animation: { duration: 350 },
      data: { nodes: gn, edges: ge },
      layout,
      behaviors: ['drag-canvas', 'zoom-canvas', 'drag-element', { type: 'hover-activate', degree: 1, inactiveState: 'inactive' }],
      node: { state: { dim: { fillOpacity: 0.15, strokeOpacity: 0.2, labelFillOpacity: 0.25, labelBackgroundOpacity: 0.1, shadowBlur: 0 }, hit: { lineWidth: 4, stroke: '#f59e0b', halo: true, haloStroke: '#f59e0b', haloLineWidth: 16, haloStrokeOpacity: 0.3 }, inactive: { fillOpacity: 0.25, labelFillOpacity: 0.35 }, active: { lineWidth: 3 } } },
      edge: { state: { dim: { strokeOpacity: 0.06, labelFillOpacity: 0.1 }, inactive: { strokeOpacity: 0.12, labelFillOpacity: 0.2 }, active: { lineWidth: 2.5 } } },
    } as never)
    graph.on('node:click', (ev: any) => { void onNode(ev.target.id, false); if (isPhone.value) { sheetOpen.value = true; sheetAt = Date.now() } })
    graph.on('node:dblclick', (ev: any) => void onNode(ev.target.id, true))
    void graph.render().then(() => { graph?.fitView({ when: 'overflow' } as never); applyFind() })
  } else {
    graph.setLayout(layout as never)
    graph.setData({ nodes: gn, edges: ge } as never)
    void graph.render().then(() => { graph?.fitView({ when: 'overflow' } as never); applyFind() })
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
  if (depth.value === 99) depth.value = 1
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
    const vols = await api.get<{ chapters: (number | null)[] }[]>(`/worlds/${w.value}/outline/volumes`, { query: { book: world.bookId }, quiet: true }).catch(() => [])
    // 章节数取"已建章节"和"卷纲规划"里较大的那个，滑块才能拖到后面的剧情
    maxCh.value = Math.max(1, ...cs.map((c) => c.no), ...vols.map((v) => (v.chapters?.[1] ?? 1) - 1))
    ch.value = Math.max(1, ...cs.map((c) => c.no))
  }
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
const relGroups = computed(() => {
  const m = new Map<string, typeof rels.value>()
  for (const r of rels.value) m.set(r.type, [...(m.get(r.type) ?? []), r])
  return [...m.entries()]
})
const shownTypes = computed(() => [...new Set(nodes.value.map((n) => n.type).filter((t) => t !== 'cluster'))])
const stats = computed(() => ({ n: nodes.value.length, e: edges.value.length, ring1: nodes.value.filter((n) => n.depth === 1).length }))
function zoom(f: number) { void graph?.zoomBy(f, { duration: 200 } as never) }
function fit() { void graph?.fitView({ when: 'always' } as never, { duration: 300 } as never) }
</script>

<template>
  <div class="graph-page">
    <div class="toolbar gv-bar">
      <div class="grp gv-center">
        <span class="lbl">中心</span>
        <div class="gv-pick" data-testid="center-search"><EntityPicker :model-value="null" :world-id="w" placeholder="搜索人物或设定，设为中心…" @pick="(h) => setCenter(h.id)" @update:model-value="() => {}" /></div>
        <span v-if="center && centerName" class="tag" style="margin: 0" title="当前中心">{{ centerName }}</span>
        <button v-if="isPhone" class="btn sm gv-more" :class="{ pri: showTools }" :aria-expanded="showTools" @click="showTools = !showTools">{{ showTools ? '收起' : '筛选' }}</button>
      </div>
      <template v-if="!isPhone || showTools">
      <div class="grp">
        <span class="lbl">查找</span>
        <input v-model="findQ" class="input gv-find" data-testid="graph-find" placeholder="在图中查找节点…（回车定位，Esc 清除）" @keydown.enter.prevent="findFocus" @keydown.esc="findQ = ''" />
        <span v-if="findQ.trim()" class="small muted">{{ findHits.length }} 个匹配</span>
      </div>
      <div class="grp">
        <span class="lbl">范围</span>
        <div class="seg">
          <button v-for="d in [1, 2, 3]" :key="d" :class="{ on: depth === d }" @click="depth = d">{{ d }} 跳</button>
          <button :class="{ on: depth === 99 }" title="整个世界的关系，不以某人为中心" @click="depth = 99">全局</button>
        </div>
      </div>
      <div class="grp">
        <span class="lbl">关系</span>
        <USelect v-model="relType" class="gv-rel" style="width: 130px"><option value="">全部类型</option><option v-for="r in sch.relTypes" :key="r.name" :value="r.name">{{ r.name }}</option></USelect>
      </div>
      <div class="grp">
        <span class="lbl">时间</span>
        <div class="seg">
          <button :class="{ on: !useSlice }" @click="useSlice = false">全书</button>
          <button :class="{ on: useSlice }" :disabled="!world.bookId" @click="useSlice = true">按章节</button>
        </div>
      </div>
      <div class="grp gv-new" style="margin-left: auto">
        <button v-if="canWrite" class="btn sm pri" @click="showRel = true">＋ 新建关系</button>
      </div>
      <div v-if="useSlice" class="slice">
        <span class="lbl">第</span>
        <input v-model.number="ch" type="range" min="1" :max="maxCh" aria-label="章节" />
        <input v-model.number="ch" type="number" min="1" :max="maxCh" class="input chno" aria-label="章节号" />
        <span class="lbl">章 / 共 {{ maxCh }} 章 · 只显示这一章时仍成立的关系</span>
      </div>
      </template>
    </div>

    <div v-if="truncated" class="banner">图太大，只显示了一部分节点。减少跳数、选一种关系类型，或换一个中心再看。</div>
    <div v-if="clustered" class="banner" style="background: var(--infobg); color: var(--info)">世界很大，已按社区聚合成簇；点灰色的簇节点展开它。</div>
    <div v-if="err" class="banner err">{{ err }}</div>

    <div class="stage card">
      <div ref="el" class="canvas" style="touch-action: none" />
      <div class="hud tl gv-hud">
        <template v-if="depth !== 99 && center">
          <b>{{ centerName }}</b> 的 {{ depth }} 跳关系 · {{ stats.n - 1 }} 个相关设定（直接相关 {{ stats.ring1 }}）· {{ stats.e }} 条关系
        </template>
        <template v-else-if="depth === 99">全局总览 · {{ stats.n }} 个设定 · {{ stats.e }} 条关系</template>
        <span v-if="loading" class="muted"> · 加载中…</span>
      </div>
      <div class="hud zoom gv-zoom">
        <button class="btn sm" title="放大" aria-label="放大" @click="zoom(1.2)">＋</button>
        <button class="btn sm" title="缩小" @click="zoom(0.8)">－</button>
        <button class="btn sm" title="适应窗口" @click="fit">⤢</button>
      </div>
      <div v-if="center && !loading && !err && nodes.length <= 1 && depth !== 99" class="empty-tip">
        <b>{{ centerName }}</b> 在{{ useSlice ? `第 ${ch} 章` : '这本书里' }}还没有关系。
        <div class="small muted" style="margin-top: 4px">{{ useSlice ? '拖动章节滑块看后面的剧情，或' : '' }}换一个中心，或点"＋ 新建关系"。</div>
      </div>
      <div v-if="!center && !loading && depth !== 99" class="empty-tip">在左上角选一个人物作为中心。</div>

      <div v-if="isPhone && sheetOpen" class="sheet-mask" @click="Date.now() - sheetAt > 400 && (sheetOpen = false)" />
      <aside class="panel card" :class="{ 'sheet-on': sheetOpen }">
        <button class="panel-x" type="button" aria-label="关闭" title="关闭" @click="sheetOpen = false">×</button>
        <template v-if="sel">
          <div class="row" style="justify-content: space-between">
            <b style="font-size: 16px">{{ sel.entity.name }}</b>
            <span class="tag" :style="{ background: sch.color(sel.entity.type), color: '#fff', margin: 0 }">{{ sel.entity.type }}</span>
          </div>
          <div v-if="sel.entity.summary" class="muted small summary">{{ sel.entity.summary }}</div>
          <div v-if="Object.keys(sel.state).length" class="kv small" style="margin-top: 8px; grid-template-columns: 56px 1fr">
            <template v-for="(v, k) in sel.state" :key="k"><div>{{ k }}</div><div>{{ v }}</div></template>
          </div>
          <div class="sec">关系 <span class="muted">{{ rels.length }}</span></div>
          <div v-for="[t, list] in relGroups" :key="t" class="rgrp">
            <div class="rt"><span class="dot" :style="{ background: sch.relColor(t) }" /> {{ t }}</div>
            <button v-for="r in list" :key="r.id" class="rel" :title="`以「${r.other_name}」为中心`" @click="setCenter(r.other_id)">
              {{ r.direction === 'in' ? '←' : '→' }} {{ r.other_name }} <span class="muted">{{ chapText(r.chapters) }}</span>
            </button>
          </div>
          <div v-if="!rels.length" class="muted small">{{ useSlice ? `第 ${ch} 章时没有关系` : '还没有关系' }}</div>
          <div class="row" style="margin-top: 10px">
            <button v-if="sel.entity.id !== center" class="btn sm pri" @click="setCenter(sel.entity.id)">以它为中心</button>
            <button class="btn sm" @click="router.push({ name: 'entity-detail', params: { world: w, id: sel.entity.id } })">打开详情</button>
          </div>
          <div class="sec">最短关系链</div>
          <div class="small muted" style="margin-bottom: 6px">从「{{ centerName }}」到：</div>
          <EntityPicker v-model="pathTarget" :world-id="w" placeholder="选择终点" />
          <button class="btn sm" style="margin-top: 6px; width: 100%" :disabled="!pathTarget || !center" @click="findPath">查找</button>
          <div v-if="pathRes && pathRes.found" class="small" style="margin-top: 6px">共 {{ pathRes.length }} 步：{{ pathText }}</div>
          <div v-else-if="pathRes" class="small muted" style="margin-top: 6px">3 跳内没有找到</div>
        </template>
        <template v-else><b>点一个节点</b><div class="muted small">这里显示它的关系。双击节点设为中心；悬停高亮直接关系。</div></template>
      </aside>

      <div class="legend gv-legend">
        <span v-for="t in shownTypes" :key="t"><span class="dot" :style="{ background: sch.color(t) }" /> {{ t }}</span>
        <span class="muted gv-lgtip">实线箭头 = 有方向 · 虚线 = 双向</span>
      </div>
    </div>
    <RelationFormModal v-model:show="showRel" :world-id="w" :src="selId && sel ? { id: sel.entity.id, name: sel.entity.name } : center ? { id: center, name: centerName } : null" :chapter="useSlice ? ch : null" @saved="fetchData" />
  </div>
</template>

<style scoped>
.toolbar .slice { flex-basis: 100%; display: flex; align-items: center; gap: 10px; padding-top: 8px; border-top: 1px dashed var(--line); }
.toolbar .slice input[type='range'] { flex: 1; max-width: 520px; }
.chno { width: 80px; min-height: 30px; padding: 3px 8px; }
.stage { position: relative; padding: 0; height: calc(100vh - 220px); min-height: 480px; overflow: hidden; background:
  radial-gradient(circle at 40% 50%, color-mix(in srgb, var(--brand) 5%, transparent), transparent 60%), var(--panel); }
.canvas { width: 100%; height: 100%; touch-action: none; }
.panel-x { display: none; }
.gv-pick { width: 240px; }
.gv-find { width: 180px; }
.sheet-mask { display: none; }
@media (max-width: 1199px) {
  .stage { height: calc(100dvh - 240px); }
  .gv-find { width: 150px; }
}
@media (max-width: 767px) {
  .gv-center { width: 100%; flex-wrap: nowrap; }
  .gv-pick { flex: 1; min-width: 0; width: auto; }
  .gv-center .tag { max-width: 90px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .gv-more { flex: none; min-height: 38px; padding: 0 14px; }
  .gv-bar .grp { width: 100%; }
  .gv-bar .grp .lbl { width: 32px; flex: none; }
  .gv-bar .seg { flex: 1; }
  .gv-bar .seg button { flex: 1; }
  .gv-find { flex: 1; width: auto; min-width: 0; }
  .gv-rel { flex: 1; width: auto !important; min-width: 0; }
  .gv-new { margin-left: 0 !important; }
  .gv-new .btn { width: 100%; min-height: 38px; }
  .toolbar .slice { flex-wrap: wrap; gap: 6px; }
  .toolbar .slice input[type='range'] { flex: 1 1 100%; max-width: none; order: 3; }
  .stage { height: calc(100dvh - 190px - env(safe-area-inset-bottom)); min-height: 360px; }
  .gv-hud { right: 56px; left: 8px !important; top: 8px !important; font-size: 11px; padding: 4px 8px; }
  .gv-zoom { left: auto !important; right: 8px; top: 8px !important; }
  .gv-zoom .btn { width: 38px; min-height: 38px; }
  .gv-legend { left: 8px !important; right: 8px !important; bottom: 8px !important; flex-wrap: nowrap; overflow-x: auto; white-space: nowrap; scrollbar-width: none; }
  .gv-lgtip { display: none; }
  .empty-tip { max-width: 86%; top: 36%; }
  /* 节点详情：底部弹层，点节点才出现，可点 × 或遮罩关闭 */
  .sheet-mask { display: block; position: absolute; inset: 0; z-index: 4; background: rgba(15, 23, 42, .25); }
  .panel { display: none; z-index: 5; left: 0 !important; right: 0 !important; top: auto !important; bottom: 0 !important; width: auto !important; max-height: 62%; border-radius: 16px 16px 0 0; padding-top: 18px; padding-bottom: calc(14px + env(safe-area-inset-bottom)); }
  .panel.sheet-on { display: block; animation: gv-up .18s ease-out; }
  .panel-x { display: inline-flex; align-items: center; justify-content: center; position: absolute; top: 6px; right: 8px; width: 36px; height: 36px; border: 0; background: none; font-size: 24px; color: var(--muted); cursor: pointer; z-index: 2; }
  .panel > .row:first-of-type { padding-right: 36px; }
  .rel { padding: 9px 8px; }
}
@keyframes gv-up { from { transform: translateY(40px); opacity: 0; } }
.hud { position: absolute; font-size: 12px; background: color-mix(in srgb, var(--panel) 88%, transparent); border: 1px solid var(--line); border-radius: 8px; padding: 5px 10px; backdrop-filter: blur(4px); }
.hud.tl { left: 12px; top: 12px; }
.hud.zoom { left: 12px; top: 50px; display: flex; flex-direction: column; gap: 4px; padding: 4px; }
.hud.zoom .btn { width: 28px; padding: 0; }
.empty-tip { position: absolute; left: 50%; top: 30%; transform: translate(-50%, -50%); text-align: center; background: var(--panel); border: 1px solid var(--line); border-radius: 10px; padding: 14px 20px; box-shadow: var(--shadow); max-width: 360px; }
.panel { position: absolute; right: 12px; top: 12px; bottom: 56px; width: 280px; padding: 14px; font-size: 13px; overflow: auto; box-shadow: var(--shadow); }
.summary { margin-top: 6px; display: -webkit-box; -webkit-line-clamp: 4; -webkit-box-orient: vertical; overflow: hidden; }
.sec { margin: 14px 0 6px; font-weight: 600; font-size: 12px; color: var(--muted); letter-spacing: .5px; border-top: 1px solid var(--line); padding-top: 10px; }
.rgrp { margin-bottom: 8px; }
.rt { font-size: 12px; color: var(--muted); margin-bottom: 2px; }
.rel { display: block; width: 100%; text-align: left; font: inherit; font-size: 13px; border: 0; background: none; color: var(--text); padding: 3px 6px; border-radius: 6px; cursor: pointer; }
.rel:hover { background: var(--brand2); color: var(--brand); }
.legend { position: absolute; left: 12px; bottom: 12px; right: 304px; background: color-mix(in srgb, var(--panel) 90%, transparent); border: 1px solid var(--line); border-radius: 8px; padding: 6px 10px; font-size: 12px; display: flex; flex-wrap: wrap; gap: 4px 12px; }
</style>
