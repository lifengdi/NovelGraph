<script setup lang="ts">
import UModal from '@/components/ui/UModal.vue'
import USelect from '@/components/ui/USelect.vue'
// 地图：Leaflet CRS.Simple，坐标是底图像素 [x, y]（原点左上，y 向下）。对照 demo app2.js drawMap()、app7.js zoomMap/showPlace/addPlace/finishRegion/editRegion/addRouteStop。
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, shallowRef, watch } from 'vue'
import { useRouter } from 'vue-router'
import { useMessage } from 'naive-ui'
import L from 'leaflet'
import 'leaflet/dist/leaflet.css'
import { api, ConflictError } from '@/api/client'
import { useWorldStore } from '@/stores/world'
import EmptyState from '@/components/EmptyState.vue'
import LoadingSkeleton from '@/components/LoadingSkeleton.vue'
import { useViewport } from '@/composables/useViewport'
import { centroid, esc, lineXY, pointXY, reached, samePt, stopChapters, type Feature, type Layer, type Pt } from '@/components/map/mapModel'

interface Ent { id: string; type: string; name: string; summary: string | null; attrs: Record<string, unknown>; version: number }
type Mode = 'view' | 'move' | 'point' | 'region' | 'route' | 'del'
const MODES: [Mode, string, boolean][] = [['view', '✋ 浏览/平移', false], ['move', '↔ 移动地点', true], ['point', '📍 添加地点', true], ['region', '⬠ 画区域', true], ['route', '〰 编辑路线', true], ['del', '🗑 删除', true]]
const HINT: Record<Mode, string> = {
  view: '拖动画面平移，滚轮或右上角按钮缩放，点地点看详情，双击区域编辑',
  move: '按住地点拖到新位置，松手即保存',
  point: '在地图上点一下，放一个地点',
  region: '依次点击区域的顶点，点「完成区域」结束（至少 3 个点）',
  route: '依次点击地点，把它们加到某个人物路线的末尾；会问你是第几章到达',
  del: '点地点、区域，或路线上的序号标签删除',
}

const world = useWorldStore()
const { isPhone, isCompact } = useViewport()
const router = useRouter()
const msg = useMessage()
const wid = computed(() => world.current?.id ?? '')
const canWrite = computed(() => world.canWrite)

const layers = ref<Layer[]>([])
const layerId = ref<string>('')
const features = ref<Feature[]>([])
const ents = ref<Ent[]>([])
const loading = ref(true)
const err = ref('')
const mode = ref<Mode>('view')
const sel = ref<string | null>(null)
const drawPts = ref<Pt[]>([])
const chapterN = ref(1)
const maxCh = ref(1)
const playing = ref(false)
const zoomPct = ref(100)
const mapEl = ref<HTMLDivElement>()

const layer = computed(() => layers.value.find((l) => l.id === layerId.value) ?? null)
const entMap = computed(() => new Map(ents.value.map((e) => [e.id, e])))
const places = computed(() => features.value.filter((f) => f.kind === 'point'))
const regions = computed(() => features.value.filter((f) => f.kind === 'polygon'))
const routes = computed(() => features.value.filter((f) => f.kind === 'polyline'))
const persons = computed(() => ents.value.filter((e) => e.type === '人物'))
const freePlaces = computed(() => ents.value.filter((e) => e.type === '地点' && !places.value.some((f) => f.entity_id === e.id)))
const children = computed(() => layers.value.filter((l) => l.parent_id === layerId.value))
const parentLayer = computed(() => layers.value.find((l) => l.id === layer.value?.parent_id) ?? null)
const selPlace = computed(() => places.value.find((f) => f.id === sel.value) ?? null)
const selEnt = computed(() => (selPlace.value?.entity_id ? entMap.value.get(selPlace.value.entity_id) ?? null : null))
const nameOf = (f: Feature) => f.name || (f.entity_id ? entMap.value.get(f.entity_id)?.name : '') || '（未命名）'

// ---------- 数据加载 ----------
async function loadLayers(keep = true) {
  layers.value = await api.get<Layer[]>(`/worlds/${wid.value}/maps`)
  if (!keep || !layers.value.some((l) => l.id === layerId.value)) {
    const saved = localStorage.getItem('ng_map_' + wid.value)
    layerId.value = layers.value.find((l) => l.id === saved)?.id ?? layers.value.find((l) => !l.parent_id)?.id ?? layers.value[0]?.id ?? ''
  }
}
async function loadFeatures() {
  features.value = layerId.value ? await api.get<Feature[]>(`/worlds/${wid.value}/maps/${layerId.value}/features`) : []
  const mx = Math.max(1, ...routes.value.flatMap((f) => stopChapters(f)))
  if (mx > maxCh.value) maxCh.value = mx
}
async function loadEnts() {
  const q = (type: string) => api.get<Ent[]>(`/worlds/${wid.value}/entities`, { query: { type, limit: 500 }, quiet: true }).catch(() => [] as Ent[])
  const [a, b] = await Promise.all([q('地点'), q('人物')])
  ents.value = [...a, ...b]
}
async function loadMaxChapter() {
  if (!world.bookId) return
  try {
    const cs = await api.get<{ no: number }[]>(`/worlds/${wid.value}/chapters`, { query: { book: world.bookId, limit: 500 }, quiet: true })
    maxCh.value = Math.max(maxCh.value, ...cs.map((c) => c.no), 1)
  } catch {
    /* 没有章节接口时用路线里的最大章节 */
  }
}
async function init() {
  if (!wid.value) return
  loading.value = true
  err.value = ''
  try {
    await Promise.all([loadLayers(false), loadEnts()])
    await loadFeatures()
    await loadMaxChapter()
    chapterN.value = maxCh.value
  } catch (e) {
    err.value = (e as Error).message
  } finally {
    loading.value = false
  }
  await nextTick()
  await mountMap()
}
async function reloadFeatures() {
  try {
    await loadFeatures()
  } catch (e) {
    msg.error((e as Error).message)
  }
}
async function guard<T>(fn: () => Promise<T>, ok?: string): Promise<T | undefined> {
  try {
    const r = await fn()
    if (ok) msg.success(ok)
    return r
  } catch (e) {
    if (e instanceof ConflictError) {
      await reloadFeatures()
      msg.warning('这个对象刚被别人改过，已刷新')
    } else msg.error((e as Error).message)
    return undefined
  }
}

// ---------- Leaflet ----------
let map: L.Map | null = null
let img: L.Layer | null = null
let fg: L.LayerGroup | null = null
let rafPlay: number | undefined
const H = () => layer.value?.height ?? 0
const ll = (p: Pt): L.LatLng => L.latLng(H() - p[1], p[0])
const xy = (p: L.LatLng): Pt => [Math.round(p.lng), Math.round(H() - p.lat)]
const mapRef = shallowRef<L.Map | null>(null)

async function mountMap() {
  if (!mapEl.value || map || !layer.value) return
  map = L.map(mapEl.value, { crs: L.CRS.Simple, minZoom: -4, maxZoom: 4, zoomSnap: 0.25, zoomDelta: 0.5, wheelPxPerZoomLevel: 90, attributionControl: false, zoomControl: false, doubleClickZoom: false })
  fg = L.layerGroup().addTo(map)
  map.on('zoomend', () => (zoomPct.value = Math.round(100 * 2 ** (map!.getZoom() - fitZoom))))
  map.on('click', onMapClick)
  mapRef.value = map
  setBase()
}
let fitZoom = 0
function setBase(fit = true) {
  if (!map || !layer.value) return
  img?.remove()
  const blank = !layer.value.image_url
  const bx = blank ? canvasBox.value : { x0: 0, y0: 0, x1: layer.value.width, y1: layer.value.height }
  const b: L.LatLngBoundsExpression = [[bx.y0, bx.x0], [bx.y1, bx.x1]]
  if (!blank) img = L.imageOverlay(`${layer.value.image_url}?v=${layer.value.version}`, b).addTo(map)
  else img = blankCanvas(bx).addTo(map)
  // 空白画布像 draw.io 一样可以往四周拖出去画：可平移范围放大到画布的 2 倍；在外面放东西，画布会自动长过去
  map.setMaxBounds(L.latLngBounds(b).pad(blank ? 1 : 0.5))
  shownBox = bx
  if (fit) {
    resetView()
    fitZoom = map.getZoom()
    zoomPct.value = 100
  }
  draw()
}
// 没有底图：画一张浅色画布 + 网格（每 100 像素一条细线，每 500 一条粗线），方便对位
interface Box { x0: number; y0: number; x1: number; y1: number }
let shownBox: Box | null = null
const MARGIN = 300 // 内容离画布边缘至少留这么多，不够就自动扩大
const snap = (v: number, up: boolean) => (up ? Math.ceil(v / 100) * 100 : Math.floor(v / 100) * 100)
/** 空白画布的实际范围：初始尺寸 ∪ 所有要素外扩 MARGIN（可以长到负坐标），按 100 对齐。 */
const canvasBox = computed<Box>(() => {
  const l = layer.value
  const box: Box = { x0: 0, y0: 0, x1: l?.width ?? 2000, y1: l?.height ?? 1400 }
  for (const f of features.value) {
    const pts = f.kind === 'point' ? [pointXY(f)].filter(Boolean) as Pt[] : lineXY(f)
    for (const [x, y] of pts) {
      box.x0 = Math.min(box.x0, snap(x - MARGIN, false)); box.y0 = Math.min(box.y0, snap(y - MARGIN, false))
      box.x1 = Math.max(box.x1, snap(x + MARGIN, true)); box.y1 = Math.max(box.y1, snap(y + MARGIN, true))
    }
  }
  return box
})
watch(canvasBox, (b) => {
  if (!map || !layer.value || layer.value.image_url || !shownBox) return
  if (b.x0 !== shownBox.x0 || b.y0 !== shownBox.y0 || b.x1 !== shownBox.x1 || b.y1 !== shownBox.y1) {
    const c = map.getCenter(), z = map.getZoom()
    setBase(false)
    map.setView(c, z, { animate: false })
  }
})
function blankCanvas(b: Box): L.Layer {
  // 单独的底层窗格，保证画布在所有要素下面
  if (map && !map.getPane('ngCanvas')) { const pn = map.createPane('ngCanvas'); pn.style.zIndex = '150' }
  const pane = 'ngCanvas'
  const g = L.layerGroup()
  const dark = document.documentElement.classList.contains('dark')
  L.rectangle([[b.y0, b.x0], [b.y1, b.x1]], { stroke: true, color: dark ? '#3b4a5a' : '#d6d0bf', weight: 1, fillColor: dark ? '#1a2430' : '#f7f3e8', fillOpacity: 1, interactive: false, pane }).addTo(g)
  const line = (v: number) => ({ pane, color: dark ? '#2b3a4a' : '#e6dfcc', weight: v % 500 ? 0.6 : 1.2, interactive: false })
  for (let x = b.x0 + 100; x < b.x1; x += 100) L.polyline([[b.y0, x], [b.y1, x]], line(x)).addTo(g)
  for (let y = b.y0 + 100; y < b.y1; y += 100) L.polyline([[y, b.x0], [y, b.x1]], line(y)).addTo(g)
  return g
}
function resetView() {
  if (!map || !layer.value) return
  map.invalidateSize()
  const b = layer.value.image_url ? { x0: 0, y0: 0, x1: layer.value.width, y1: layer.value.height } : canvasBox.value
  map.fitBounds([[b.y0, b.x0], [b.y1, b.x1]])
}
const zoomBy = (d: number) => map?.setZoom(map.getZoom() + d)

function dotIcon(color: string, name: string, on: boolean, withLabel: boolean) {
  return L.divIcon({
    className: 'ng-pl', iconSize: [14, 14], iconAnchor: [7, 7],
    html: `<div class="ng-pl-w"><i class="ng-pl-dot${on ? ' on' : ''}" style="background:${color}"></i>${withLabel ? `<b class="ng-pl-lab">${esc(name)}</b>` : ''}</div>`,
  })
}
const textIcon = (text: string, cls = '') => L.divIcon({ className: 'ng-tx', iconSize: [0, 0], html: `<span class="ng-tx-i ${cls}">${esc(text)}</span>` })

function draw() {
  if (!map || !fg || !layer.value) return
  fg.clearLayers()
  const interactiveShapes = mode.value === 'view' || mode.value === 'del'
  // 区域
  for (const f of regions.value) {
    const pts = lineXY(f)
    const poly = L.polygon(pts.map(ll), { color: '#a8a29e', weight: 1, fillColor: f.style?.color || '#e2e8f0', fillOpacity: 0.55, interactive: interactiveShapes }).addTo(fg)
    poly.on('click', (e) => {
      L.DomEvent.stopPropagation(e)
      if (mode.value === 'del') void askDelete(f, `删除区域「${nameOf(f)}」？`)
    })
    poly.on('dblclick', (e) => {
      L.DomEvent.stopPropagation(e)
      if (mode.value === 'view' && canWrite.value) openRegion(f)
    })
    L.marker(ll(f.label_pos ?? centroid(pts)), { icon: textIcon(nameOf(f), 'rg'), interactive: false }).addTo(fg)
  }
  // 路线：按回放章节只画已到达的站
  for (const f of routes.value) {
    const all = lineXY(f)
    const got = reached(f, chapterN.value)
    const color = f.style?.color || '#e11d48'
    if (got.length > 1) L.polyline(got.map(ll), { color, weight: 3, dashArray: '8 6', interactive: false }).addTo(fg)
    if (mode.value === 'route' || mode.value === 'del') {
      const ch = stopChapters(f)
      all.forEach((p, i) => {
        if (ch[i] > chapterN.value) return
        const m = L.marker(ll(p), { icon: textIcon(`${i + 1}·第${ch[i]}章`, 'rt'), interactive: mode.value === 'del' }).addTo(fg!)
        if (mode.value === 'del') m.on('click', (e) => { L.DomEvent.stopPropagation(e); void askDeleteStop(f, i) })
      })
    }
    if (got.length) L.marker(ll(got[got.length - 1]), { icon: L.divIcon({ className: 'ng-tx', iconSize: [0, 0], html: '<span class="ng-tx-i" style="font-size:20px;transform:translate(-50%,-130%)">🧙</span>' }), interactive: false, zIndexOffset: 500 })
      .bindTooltip(esc(f.entity_id ? entMap.value.get(f.entity_id)?.name : '路线') + ` · 第 ${chapterN.value} 章`, { direction: 'top', offset: [0, -22] }).addTo(fg)
  }
  // 地点
  for (const f of places.value) {
    const p = pointXY(f)
    if (!p) continue
    const been = routes.value.some((r) => reached(r, chapterN.value).some((q) => samePt(q, p)))
    const on = sel.value === f.id
    const free = !!f.label_pos
    const m = L.marker(ll(p), { icon: dotIcon(been ? '#e11d48' : '#1d4ed8', nameOf(f), on, !free), draggable: mode.value === 'move' && canWrite.value, zIndexOffset: on ? 400 : 100 }).addTo(fg)
    const e = f.entity_id ? entMap.value.get(f.entity_id) : null
    m.bindTooltip(esc(nameOf(f)) + (e?.summary ? '：' + esc(e.summary.slice(0, 60)) : ''), { direction: 'top', offset: [0, -8] })
    m.on('click', (ev) => {
      L.DomEvent.stopPropagation(ev)
      if (mode.value === 'view') sel.value = f.id
      else if (mode.value === 'route') openStop(f)
      else if (mode.value === 'del') void askDelete(f, `从地图上移除「${nameOf(f)}」？（地点设定保留，只是不在地图上显示）`)
    })
    m.on('dragend', () => void movePlace(f, xy(m.getLatLng())))
    if (free) L.marker(ll(f.label_pos!), { icon: textIcon(nameOf(f), 'pt'), interactive: false }).addTo(fg)
  }
  // 画区域的临时图形
  if (drawPts.value.length) {
    L.polyline(drawPts.value.map(ll), { color: '#2f6f5e', weight: 2, dashArray: '4', interactive: false }).addTo(fg)
    drawPts.value.forEach((p) => L.circleMarker(ll(p), { radius: 4, color: '#2f6f5e', fillOpacity: 1, interactive: false }).addTo(fg!))
  }
  map.getContainer().style.cursor = mode.value === 'point' || mode.value === 'region' ? 'crosshair' : ''
}
watch([features, mode, sel, chapterN, ents, drawPts], draw, { deep: true })
watch(layerId, async (v) => {
  localStorage.setItem('ng_map_' + wid.value, v)
  sel.value = null
  drawPts.value = []
  await reloadFeatures()
  if (!map) await mountMap()
  else setBase()
})
watch(mode, () => (drawPts.value = []))

function onMapClick(e: L.LeafletMouseEvent) {
  const p = xy(e.latlng)
  if (!layer.value) return
  // 有底图时只能点在图内；空白画布可以点在任何地方，画布随后自动扩大
  if (layer.value.image_url && (p[0] < 0 || p[1] < 0 || p[0] > layer.value.width || p[1] > layer.value.height)) return
  if (mode.value === 'point') openPlace(p)
  else if (mode.value === 'region') drawPts.value = [...drawPts.value, p]
  else if (mode.value === 'view') sel.value = null
}

// ---------- 写操作 ----------
const base = () => `/worlds/${wid.value}/maps/${layerId.value}/features`
async function movePlace(f: Feature, p: Pt) {
  await guard(() => api.put(`/worlds/${wid.value}/map-features/${f.id}`, { coords: p }, { version: f.version }), `已移动「${nameOf(f)}」`)
  await reloadFeatures()
}
async function askDelete(f: Feature, text: string) {
  if (!confirm(text)) return
  await guard(() => api.del(`/worlds/${wid.value}/map-features/${f.id}`, { version: f.version }), '已删除')
  if (sel.value === f.id) sel.value = null
  await reloadFeatures()
}

// 添加地点
const placeDlg = reactive({ open: false, pos: [0, 0] as Pt, bind: '', name: '', summary: '', busy: false })
function openPlace(p: Pt) {
  Object.assign(placeDlg, { open: true, pos: p, bind: '', name: '', summary: '' })
}
async function submitPlace() {
  placeDlg.busy = true
  const r = await guard(async () => {
    let id = placeDlg.bind
    let name = entMap.value.get(id)?.name ?? ''
    if (!id) {
      name = placeDlg.name.trim()
      if (!name) throw new Error('请填名称，或选择一个已有地点')
      const e = await api.post<Ent>(`/worlds/${wid.value}/entities`, { type: '地点', name, summary: placeDlg.summary || null })
      id = e.id
      await loadEnts()
    }
    return api.post(base(), { kind: 'point', coords: placeDlg.pos, entity_id: id, name })
  }, '已添加地点')
  placeDlg.busy = false
  if (r) {
    placeDlg.open = false
    await reloadFeatures()
  }
}

// 区域
const regionDlg = reactive({ open: false, id: '' as string, version: 0, name: '', color: '#e9d5ff', lx: 0, ly: 0, pts: [] as Pt[], busy: false })
function finishRegion() {
  if (drawPts.value.length < 3) return void msg.warning('至少点 3 个顶点')
  const c = centroid(drawPts.value)
  Object.assign(regionDlg, { open: true, id: '', version: 0, name: '', color: '#e9d5ff', lx: c[0], ly: c[1], pts: [...drawPts.value] })
}
function openRegion(f: Feature) {
  const lp = f.label_pos ?? centroid(lineXY(f))
  Object.assign(regionDlg, { open: true, id: f.id, version: f.version, name: f.name ?? '', color: f.style?.color ?? '#e2e8f0', lx: lp[0], ly: lp[1], pts: lineXY(f) })
}
async function submitRegion() {
  if (!regionDlg.name.trim()) return void msg.warning('请填区域名')
  regionDlg.busy = true
  const body = { name: regionDlg.name.trim(), style: { color: regionDlg.color }, label_pos: [Number(regionDlg.lx), Number(regionDlg.ly)] }
  const r = await guard(() => regionDlg.id
    ? api.put(`/worlds/${wid.value}/map-features/${regionDlg.id}`, body, { version: regionDlg.version })
    : api.post(base(), { kind: 'polygon', coords: regionDlg.pts, ...body }), regionDlg.id ? '已保存' : '已新建区域')
  regionDlg.busy = false
  if (r) {
    regionDlg.open = false
    drawPts.value = []
    await reloadFeatures()
  }
}

// 路线
const stopDlg = reactive({ open: false, place: null as Feature | null, traveler: '', chapter: 1, busy: false })
const lastTraveler = ref('')
function routeOf(traveler: string) {
  return routes.value.find((f) => f.entity_id === traveler && f.book_id === (world.bookId ?? null))
}
function openStop(place: Feature) {
  const t = lastTraveler.value || persons.value[0]?.id || ''
  stopDlg.place = place
  stopDlg.traveler = t
  stopDlg.open = true
  suggestChapter()
}
function suggestChapter() {
  const r = stopDlg.traveler ? routeOf(stopDlg.traveler) : undefined
  stopDlg.chapter = r ? Math.max(...stopChapters(r), 0) + 1 : 1
}
async function writeRoute(f: Feature | undefined, traveler: string, stops: [Pt, number][], extra: Partial<Feature['style']> = {}) {
  const sorted = [...stops].sort((a, b) => a[1] - b[1])
  const chapters = sorted.map((s) => s[1])
  const body: Record<string, unknown> = { coords: sorted.map((s) => s[0]), style: { ...(f?.style ?? {}), ...extra, stops: chapters } }
  if (world.bookId) {
    body.book_id = world.bookId
    body.chapters = [Math.min(...chapters), Math.max(...chapters) + 1]
  }
  return f
    ? api.put(`/worlds/${wid.value}/map-features/${f.id}`, body, { version: f.version })
    : api.post(base(), { kind: 'polyline', entity_id: traveler, ...body, style: { color: '#e11d48', ...(body.style as object) } })
}
async function submitStop() {
  const p = stopDlg.place && pointXY(stopDlg.place)
  if (!p || !stopDlg.traveler || !(stopDlg.chapter >= 1)) return void msg.warning('请选人物并填章节')
  stopDlg.busy = true
  const f = routeOf(stopDlg.traveler)
  const cur: [Pt, number][] = f ? (() => { const c = stopChapters(f); return lineXY(f).map((q, i) => [q, c[i]] as [Pt, number]) })() : []
  const r = await guard(() => writeRoute(f, stopDlg.traveler, [...cur, [p, Math.floor(stopDlg.chapter)]]), '已加入路线')
  stopDlg.busy = false
  if (r) {
    lastTraveler.value = stopDlg.traveler
    stopDlg.open = false
    maxCh.value = Math.max(maxCh.value, Math.floor(stopDlg.chapter))
    await reloadFeatures()
  }
}
async function setStopChapter(f: Feature, i: number, ch: number) {
  if (!(ch >= 1)) return
  const c = stopChapters(f)
  const stops = lineXY(f).map((q, k) => [q, k === i ? Math.floor(ch) : c[k]] as [Pt, number])
  await guard(() => writeRoute(f, f.entity_id ?? '', stops))
  await reloadFeatures()
}
async function askDeleteStop(f: Feature, i: number) {
  if (!confirm(`删除这条路线的第 ${i + 1} 站？`)) return
  const c = stopChapters(f)
  const stops = lineXY(f).map((q, k) => [q, c[k]] as [Pt, number]).filter((_, k) => k !== i)
  if (!stops.length) await guard(() => api.del(`/worlds/${wid.value}/map-features/${f.id}`, { version: f.version }), '路线已删除')
  else await guard(() => writeRoute(f, f.entity_id ?? '', stops), '已删除路线上的一站')
  await reloadFeatures()
}
async function setRouteColor(f: Feature, color: string) {
  await guard(() => api.put(`/worlds/${wid.value}/map-features/${f.id}`, { style: { ...(f.style ?? {}), color } }, { version: f.version }))
  await reloadFeatures()
}
const placeAt = (p: Pt) => {
  const hit = places.value.find((f) => { const q = pointXY(f); return q && samePt(q, p) })
  return hit ? nameOf(hit) : `(${p[0]}, ${p[1]})`
}

// 地点详情（侧栏）
const edit = reactive({ name: '', lx: null as number | null, ly: null as number | null, busy: false })
watch(selPlace, (f) => {
  edit.name = f?.name ?? ''
  edit.lx = f?.label_pos?.[0] ?? null
  edit.ly = f?.label_pos?.[1] ?? null
})
async function savePlace() {
  const f = selPlace.value
  if (!f) return
  const lp = edit.lx != null && edit.ly != null ? [Number(edit.lx), Number(edit.ly)] : null
  await guard(() => api.put(`/worlds/${wid.value}/map-features/${f.id}`, { name: edit.name.trim() || null, label_pos: lp }, { version: f.version }), '已保存')
  await reloadFeatures()
}
async function resetLabel() {
  edit.lx = edit.ly = null
  await savePlace()
}
const arrivals = computed(() => {
  const p = selPlace.value && pointXY(selPlace.value)
  if (!p) return []
  return routes.value.flatMap((r) => { const c = stopChapters(r); return lineXY(r).flatMap((q, i) => (samePt(q, p) ? [`${r.entity_id ? entMap.value.get(r.entity_id)?.name ?? '人物' : '路线'} 第 ${c[i]} 章`] : [])) })
})
const openEntity = (id: string) => router.push({ name: 'entity-detail', params: { world: wid.value, id } })

// ---------- 图层管理 ----------
const upDlg = reactive({ open: false, name: '', parent: '', file: null as File | null, busy: false, replace: false, blank: false, w: 2000, h: 1400 })
function openUpload(replace = false) {
  Object.assign(upDlg, { open: true, name: replace ? (layer.value?.name ?? '') : '', parent: '', file: null, replace, blank: false, w: 2000, h: 1400 })
}
async function submitUpload() {
  const blank = !upDlg.replace && upDlg.blank
  if (!blank && !upDlg.file) return void msg.warning('请选择底图文件（PNG、JPEG、WebP，≤ 20 MB），或选"先不上传底图"')
  if (!upDlg.replace && !upDlg.name.trim()) return void msg.warning('请填地图名称')
  upDlg.busy = true
  const fd = new FormData()
  if (blank) {
    fd.append('width', String(upDlg.w))
    fd.append('height', String(upDlg.h))
  } else fd.append('file', upDlg.file!)
  const r = await guard(async () => {
    if (upDlg.replace) return api.put<Layer>(`/worlds/${wid.value}/maps/${layerId.value}/image`, fd, { version: layer.value!.version })
    fd.append('name', upDlg.name.trim())
    if (upDlg.parent) fd.append('parent_id', upDlg.parent)
    return api.post<Layer>(`/worlds/${wid.value}/maps`, fd)
  }, upDlg.replace ? (layer.value?.has_image === false ? '已上传底图，请检查要素位置' : '底图已更换，请检查要素位置') : blank ? '已新建空白地图' : '已上传')
  upDlg.busy = false
  if (r) {
    upDlg.open = false
    const was = layerId.value
    await loadLayers(true)
    if (!upDlg.replace) layerId.value = r.id
    else if (was === layerId.value) setBase()
  }
}
async function renameLayer() {
  const l = layer.value
  const n = l && prompt('地图名称', l.name)?.trim()
  if (!l || !n || n === l.name) return
  await guard(() => api.put(`/worlds/${wid.value}/maps/${l.id}`, { name: n }, { version: l.version }), '已重命名')
  await loadLayers(true)
}
async function deleteLayer() {
  const l = layer.value
  if (!l || !confirm(`删除地图「${l.name}」及其上的 ${features.value.length} 个要素？（可在回收站恢复）`)) return
  const r = await guard(() => api.del(`/worlds/${wid.value}/maps/${l.id}`, { version: l.version }), '已删除地图')
  if (r !== undefined) {
    map?.remove()
    map = null
    img = null
    await loadLayers(false)
    await reloadFeatures()
    await nextTick()
    await mountMap()
  }
}
const treeLabel = (l: Layer) => (l.parent_id ? '└ ' : '') + l.name

// ---------- 回放 ----------
function play() {
  if (playing.value) return stop()
  playing.value = true
  let c = 1
  const step = Math.max(1, Math.ceil(maxCh.value / 80))
  const tick = () => {
    c += step
    chapterN.value = Math.min(c, maxCh.value)
    if (c >= maxCh.value) return stop()
    rafPlay = window.setTimeout(tick, 60)
  }
  chapterN.value = 1
  rafPlay = window.setTimeout(tick, 60)
}
function stop() {
  playing.value = false
  window.clearTimeout(rafPlay)
}

onMounted(init)
watch(wid, async () => {
  map?.remove()
  map = null
  img = null
  await init()
})
onBeforeUnmount(() => {
  stop()
  map?.remove()
  map = null
})
</script>

<template>
  <div class="map-page">
    <div class="row map-head" style="margin-bottom: 8px">
      <h2 style="margin: 0">地图</h2>
      <template v-if="layers.length">
        <USelect v-model="layerId" inline class="map-layer" aria-label="选择地图"><option v-for="l in layers" :key="l.id" :value="l.id">{{ treeLabel(l) }}</option></USelect>
        <span v-if="parentLayer" class="small">↑ <a href="#" @click.prevent="layerId = parentLayer.id">{{ parentLayer.name }}</a></span>
        <span v-if="children.length" class="small muted">子图：<a v-for="c in children" :key="c.id" href="#" style="margin-right: 6px" @click.prevent="layerId = c.id">{{ c.name }}</a></span>
      </template>
      <span style="margin-left: auto" class="row map-admin">
        <template v-if="canWrite">
          <button class="btn sm" @click="openUpload(false)">＋ 新建地图 / 子图</button>
          <button v-if="layer" class="btn sm" @click="openUpload(true)">{{ layer.has_image === false ? "上传底图" : "换底图" }}</button>
          <button v-if="layer" class="btn sm" @click="renameLayer">重命名</button>
          <button v-if="layer" class="btn sm" style="color: var(--err)" @click="deleteLayer">删除地图</button>
        </template>
      </span>
    </div>

    <LoadingSkeleton v-if="loading" />
    <div v-else-if="err" class="banner err">加载失败：{{ err }} <button class="btn sm" @click="init">重试</button></div>
    <div v-else-if="!layers.length" class="card">
      <EmptyState title="这个世界还没有地图" hint="可以上传一张自己画的底图（PNG、JPEG、WebP，≤ 20 MB），也可以先用空白画布标注地点、区域和人物路线，以后再补底图。" icon="🗺">
        <button v-if="canWrite" class="btn pri" @click="openUpload(false)">新建地图</button>
        <span v-else class="muted small">只有编辑者和所有者能上传。</span>
      </EmptyState>
    </div>
    <template v-else>
      <div class="gtool row map-ch" style="margin-bottom: 6px">
        <b>{{ layer?.name }}</b>
        {{ world.book ? `《${world.book.name}》` : '' }}行进到第 <input v-model.number="chapterN" type="range" min="1" :max="maxCh" aria-label="回放章节" class="map-ch-r" style="width: 220px" /> <b>{{ chapterN }}</b> 章
        <button class="btn sm" @click="play">{{ playing ? '■ 停止' : '▶ 回放路线' }}</button>
      </div>
      <div class="map-dock">
       <div v-if="isPhone && mode === 'region' && drawPts.length" class="dock-draw">
         <span class="small">已点 {{ drawPts.length }} 个顶点</span>
         <button class="btn sm" @click="drawPts = []">撤销</button><button class="btn sm pri" @click="finishRegion">完成区域</button>
       </div>
       <div class="row map-modes" style="margin-bottom: 4px">
        <button v-for="[k, n, w] in MODES" :key="k" class="btn sm map-mode" :class="{ pri: mode === k }" :disabled="w && !canWrite" :aria-pressed="mode === k" @click="mode = k"><span class="mi">{{ n.split(' ')[0] }}</span><span class="mt">{{ n.split(' ')[1] }}</span></button>
        <span style="margin-left: auto" class="row map-zoomrow">
          <button class="btn sm" @click="zoomBy(0.5)">＋ 放大</button><button class="btn sm" @click="zoomBy(-0.5)">－ 缩小</button><button class="btn sm" @click="resetView">⤢ 复位</button>
          <span class="small muted">{{ zoomPct }}%</span>
        </span>
       </div>
      </div>
      <div class="small muted" style="margin-bottom: 8px">
        {{ isPhone && mode === 'view' ? '单指拖动平移，双指捏合缩放，点地点看详情；点底部工具条切换编辑' : HINT[mode] }}
        <template v-if="mode === 'region' && drawPts.length && !isPhone"> · 已点 {{ drawPts.length }} 个
          <button class="btn sm pri" @click="finishRegion">完成区域</button> <button class="btn sm" @click="drawPts = []">撤销</button></template>
      </div>

      <div class="grid map-grid">
        <div class="card map-card" style="padding: 8px; position: relative">
          <div ref="mapEl" class="ng-map" aria-label="地图画布" style="touch-action: none" />
          <div v-if="isPhone" class="map-fab">
            <button class="btn sm" aria-label="放大" @click="zoomBy(0.5)">＋</button>
            <button class="btn sm" aria-label="缩小" @click="zoomBy(-0.5)">－</button>
            <button class="btn sm" aria-label="复位" @click="resetView">⤢</button>
          </div>
          <div v-if="isCompact && selPlace" class="map-sel">
            <div class="map-sel-t"><b>{{ nameOf(selPlace) }}</b><span v-if="selEnt" class="muted small"> {{ selEnt.type }}</span></div>
            <div v-if="selEnt?.summary" class="small muted map-sel-s">{{ selEnt.summary }}</div>
            <div class="row" style="gap: 6px; margin-top: 6px">
              <button v-if="selEnt" class="btn sm pri" @click="openEntity(selEnt.id)">打开设定</button>
              <button class="btn sm" @click="sel = null">关闭</button>
            </div>
          </div>
        </div>
        <div>
          <div class="card" style="margin-bottom: 12px">
            <template v-if="selPlace">
              <h3>{{ nameOf(selPlace) }} <span v-if="selEnt" class="tag" style="background: var(--c-地点); color: #fff">{{ selEnt.type }}</span></h3>
              <p v-if="selEnt?.summary" class="small">{{ selEnt.summary }}</p>
              <div class="kv" style="grid-template-columns: 70px 1fr">
                <template v-for="(v, k) in selEnt?.attrs ?? {}" :key="k"><div>{{ k }}</div><div>{{ v }}</div></template>
                <div>坐标</div><div>{{ pointXY(selPlace)?.join(', ') }}</div>
                <div>主角到达</div><div>{{ arrivals.join('、') || '—' }}</div>
              </div>
              <div v-if="canWrite" class="kv" style="margin-top: 8px; align-items: center; grid-template-columns: 70px 1fr">
                <div>显示名</div><div><input v-model="edit.name" class="input" placeholder="默认用设定名称" /></div>
                <div>标注位置</div><div class="row" style="flex-wrap: nowrap"><input v-model.number="edit.lx" class="input" type="number" placeholder="X" aria-label="标注 X" /><input v-model.number="edit.ly" class="input" type="number" placeholder="Y" aria-label="标注 Y" /></div>
              </div>
              <div class="row" style="margin-top: 10px">
                <button v-if="selEnt" class="btn sm pri" @click="openEntity(selEnt.id)">打开设定</button>
                <template v-if="canWrite"><button class="btn sm" @click="savePlace">保存</button><button class="btn sm" @click="resetLabel">标注复位</button></template>
              </div>
            </template>
            <template v-else>
              <h3>地图概况</h3>
              <div class="small">地点 {{ places.length }} · 区域 {{ regions.length }} · 路线 {{ routes.length }}
                <span v-if="layer"> · 底图 {{ layer.width }}×{{ layer.height }} px</span></div>
              <div class="small muted" style="margin-top: 6px">红点 = 路线已到过 · 虚线 = 行进路线 · 点一个地点看详情</div>
            </template>
          </div>

          <div class="card" style="margin-bottom: 12px">
            <h3>人物路线</h3>
            <div v-if="!routes.length" class="small muted">还没有路线。切到「编辑路线」，点地点即可加入。</div>
            <div v-for="r in routes" :key="r.id" style="margin-bottom: 10px">
              <div class="row" style="gap: 6px">
                <b>{{ r.entity_id ? entMap.get(r.entity_id)?.name ?? '人物' : '（未绑定人物）' }}</b>
                <span class="small muted">{{ r.chapters ? `第 ${r.chapters[0]}–${(r.chapters[1] ?? 1) - 1} 章` : '' }}</span>
                <input type="color" :value="r.style?.color ?? '#e11d48'" :disabled="!canWrite" aria-label="路线颜色" style="margin-left: auto; width: 26px; height: 22px; padding: 0" @change="setRouteColor(r, ($event.target as HTMLInputElement).value)" />
                <button v-if="canWrite" class="btn sm" style="color: var(--err)" @click="askDelete(r, '删除整条路线？')">删</button>
              </div>
              <table class="small">
                <tr v-for="(p, i) in lineXY(r)" :key="i">
                  <td>{{ i + 1 }}</td><td>{{ placeAt(p) }}</td>
                  <td>第 <input :value="stopChapters(r)[i]" class="input" type="number" min="1" style="width: 64px; display: inline-block; padding: 1px 4px" :disabled="!canWrite" @change="setStopChapter(r, i, +($event.target as HTMLInputElement).value)" /> 章</td>
                  <td><button v-if="canWrite" class="btn sm" aria-label="删除这一站" @click="askDeleteStop(r, i)">×</button></td>
                </tr>
              </table>
            </div>
          </div>

          <div class="card">
            <h3>区域</h3>
            <div v-if="!regions.length" class="small muted">还没有区域。切到「画区域」，依次点击顶点。</div>
            <div v-for="g in regions" :key="g.id" class="row small" style="margin-bottom: 4px">
              <span class="dot" :style="{ background: g.style?.color ?? '#e2e8f0', border: '1px solid #a8a29e' }" /> {{ nameOf(g) }}
              <button v-if="canWrite" class="btn sm" style="margin-left: auto" @click="openRegion(g)">编辑</button>
            </div>
          </div>
        </div>
      </div>
    </template>

    <UModal v-model:show="placeDlg.open"><div class="card" style="width: 420px" role="dialog" aria-label="添加地点">
      <h3>添加地点</h3>
      <div class="small muted" style="margin-bottom: 8px">坐标 {{ placeDlg.pos.join(', ') }}</div>
      <label class="field"><span>绑定已有地点（还没有坐标的地点）</span>
        <USelect v-model="placeDlg.bind"><option value="">（新建一个地点）</option><option v-for="e in freePlaces" :key="e.id" :value="e.id">{{ e.name }}</option></USelect></label>
      <template v-if="!placeDlg.bind">
        <label class="field"><span>新地点名称 *</span><input v-model="placeDlg.name" class="input" maxlength="200" /></label>
        <label class="field"><span>简介</span><input v-model="placeDlg.summary" class="input" /></label>
      </template>
      <div class="row" style="justify-content: flex-end"><button class="btn" @click="placeDlg.open = false">取消</button><button class="btn pri" :disabled="placeDlg.busy" @click="submitPlace">添加</button></div>
    </div></UModal>

    <UModal v-model:show="regionDlg.open"><div class="card" style="width: 420px" role="dialog" aria-label="区域">
      <h3>{{ regionDlg.id ? '编辑区域' : '新建区域' }}</h3>
      <label class="field"><span>区域名 *</span><input v-model="regionDlg.name" class="input" /></label>
      <label class="field"><span>颜色</span><input v-model="regionDlg.color" type="color" /></label>
      <div class="grid g2"><label class="field"><span>标签 X</span><input v-model.number="regionDlg.lx" type="number" class="input" /></label><label class="field"><span>标签 Y</span><input v-model.number="regionDlg.ly" type="number" class="input" /></label></div>
      <div class="row" style="justify-content: space-between">
        <button v-if="regionDlg.id" class="btn" style="color: var(--err)" @click="() => { regionDlg.open = false; const f = features.find((x) => x.id === regionDlg.id); if (f) askDelete(f, `删除区域「${nameOf(f)}」？`) }">删除</button><span v-else />
        <span class="row"><button class="btn" @click="regionDlg.open = false">取消</button><button class="btn pri" :disabled="regionDlg.busy" @click="submitRegion">保存</button></span>
      </div>
    </div></UModal>

    <UModal v-model:show="stopDlg.open"><div class="card" style="width: 420px" role="dialog" aria-label="路线加一站">
      <h3>路线加一站 · {{ stopDlg.place ? nameOf(stopDlg.place) : '' }}</h3>
      <label class="field"><span>人物 *</span>
        <USelect v-model="stopDlg.traveler" @change="suggestChapter"><option v-for="p in persons" :key="p.id" :value="p.id">{{ p.name }}</option></USelect></label>
      <p v-if="!persons.length" class="err-text">还没有人物设定，先到设定库新建人物。</p>
      <label class="field"><span>第几章到达 *</span><input v-model.number="stopDlg.chapter" class="input" type="number" min="1" /></label>
      <p class="small muted">{{ world.book ? `路线属于《${world.book.name}》，章节区间会自动记录。` : '当前没有选书，路线不限书。' }}</p>
      <div class="row" style="justify-content: flex-end"><button class="btn" @click="stopDlg.open = false">取消</button><button class="btn pri" :disabled="stopDlg.busy || !stopDlg.traveler" @click="submitStop">加入路线</button></div>
    </div></UModal>

    <UModal v-model:show="upDlg.open"><div class="card" style="width: 440px" role="dialog" aria-label="上传底图">
      <h3>{{ upDlg.replace ? (layer?.has_image === false ? '上传底图' : '更换底图') : '新建地图 / 子图' }}</h3>
      <template v-if="!upDlg.replace">
        <label class="field"><span>地图名称 *</span><input v-model="upDlg.name" class="input" maxlength="100" /></label>
        <label class="field"><span>上级地图（作为子图时选择）</span>
          <USelect v-model="upDlg.parent"><option value="">（无，作为顶层地图）</option><option v-for="l in layers" :key="l.id" :value="l.id">{{ l.name }}</option></USelect></label>
      </template>
      <p v-else class="small muted">换底图后图片尺寸可能变化，已有要素的像素坐标不会自动调整，请检查位置。</p>
      <div v-if="!upDlg.replace" class="seg" style="margin-bottom: 10px">
        <button type="button" :class="{ on: !upDlg.blank }" @click="upDlg.blank = false">上传底图</button>
        <button type="button" :class="{ on: upDlg.blank }" @click="upDlg.blank = true">先不上传（空白画布）</button>
      </div>
      <div v-if="upDlg.blank && !upDlg.replace" class="grid g2" style="gap: 0 10px">
        <label class="field"><span>画布宽（像素坐标）</span><input v-model.number="upDlg.w" class="input" type="number" min="200" max="20000" step="100" /></label>
        <label class="field"><span>画布高</span><input v-model.number="upDlg.h" class="input" type="number" min="200" max="20000" step="100" /></label>
        <p class="small muted" style="grid-column: 1 / -1; margin-top: -4px">先在网格上标地点、画区域和路线；以后可以随时上传底图（坐标保持不变，请让底图与画布尺寸一致）。</p>
      </div>
      <label v-else class="field"><span>图片文件（PNG、JPEG、WebP，≤ 20 MB）</span><input type="file" accept="image/png,image/jpeg,image/webp" @change="upDlg.file = ($event.target as HTMLInputElement).files?.[0] ?? null" /></label>
      <div class="row" style="justify-content: flex-end"><button class="btn" @click="upDlg.open = false">取消</button><button class="btn pri" :disabled="upDlg.busy" @click="submitUpload">{{ upDlg.busy ? '处理中…' : upDlg.blank && !upDlg.replace ? '新建' : '上传' }}</button></div>
    </div></UModal>
  </div>
</template>

<style>
.map-grid { grid-template-columns: minmax(0, 1fr) 300px; align-items: start; }
.map-fab, .map-sel, .dock-draw, .map-mode .mt { display: none; }
.map-mode .mi { margin-right: 4px; }
.map-mode .mt { display: inline; }
@media (max-width: 1023px) { .map-grid { grid-template-columns: minmax(0, 1fr); } .ng-map { height: 62vh !important; min-height: 380px; } }
@media (pointer: coarse) {
  .ng-pl-w::after { content: ''; position: absolute; left: -14px; top: -14px; width: 42px; height: 42px; }
  .ng-pl-dot { width: 18px; height: 18px; margin: -2px; }
}
@media (max-width: 767px) {
  .map-page { padding-bottom: 76px; }
  .map-head { gap: 6px; }
  .map-head h2 { flex: none; }
  .map-layer { flex: 1; min-width: 0; }
  .map-admin { margin-left: 0 !important; flex: 1 1 100%; flex-wrap: nowrap; overflow-x: auto; scrollbar-width: none; }
  .map-admin::-webkit-scrollbar { display: none; }
  .map-admin .btn { flex: none; white-space: nowrap; min-height: 36px; }
  .map-ch { gap: 6px; }
  .map-ch-r { flex: 1 1 100%; width: 100% !important; order: 3; }
  .ng-map { height: calc(100dvh - 450px) !important; min-height: 300px; }
  .map-card { padding: 4px !important; }
  .map-fab { display: flex; flex-direction: column; gap: 6px; position: absolute; z-index: 500; right: 12px; top: 12px; }
  .map-fab .btn { width: 40px; min-height: 40px; padding: 0; background: var(--panel); box-shadow: 0 1px 4px rgba(15, 23, 42, .2); }
  .map-sel { display: block; position: absolute; z-index: 500; left: 12px; right: 12px; bottom: 12px; padding: 10px 12px; background: var(--panel); border: 1px solid var(--line); border-radius: 12px; box-shadow: 0 4px 16px rgba(15, 23, 42, .22); }
  .map-sel-s { display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
  /* 编辑工具：固定在底部标签栏上方的工具条，可横滑 */
  .map-dock { position: fixed; z-index: 28; left: 0; right: 0; bottom: calc(58px + env(safe-area-inset-bottom)); background: var(--panel); border-top: 1px solid var(--line); box-shadow: 0 -4px 14px rgba(15, 23, 42, .08); }
  .dock-draw { display: flex; align-items: center; gap: 8px; padding: 6px 10px; border-bottom: 1px solid var(--line); justify-content: flex-end; }
  .dock-draw .small { margin-right: auto; }
  .dock-draw .btn { min-height: 36px; }
  .map-modes { flex-wrap: nowrap !important; gap: 4px; overflow-x: auto; margin: 0 !important; padding: 6px 8px; scrollbar-width: none; }
  .map-modes::-webkit-scrollbar { display: none; }
  .map-mode { flex: none; display: inline-flex; flex-direction: column; align-items: center; gap: 0; min-width: 64px; min-height: 46px; padding: 4px 8px; line-height: 1.25; }
  .map-mode .mi { margin: 0; font-size: 17px; }
  .map-mode .mt { font-size: 11px; white-space: nowrap; }
  .map-zoomrow { display: none !important; }
}
.ng-map { height: 540px; border-radius: 6px; background: #f3efe3; }
.ng-pl-w { position: relative; }
.ng-pl-dot { display: block; width: 14px; height: 14px; border-radius: 50%; border: 2px solid #fff; box-sizing: border-box; box-shadow: 0 0 2px rgba(0, 0, 0, .5); }
.ng-pl-dot.on { outline: 2px solid #111; }
.ng-pl-lab { position: absolute; left: 18px; top: -1px; white-space: nowrap; font-size: 12px; font-weight: 500; color: #1f2937; text-shadow: 0 0 3px #fff, 0 0 3px #fff; }
.ng-tx-i { position: absolute; white-space: nowrap; transform: translate(-50%, -50%); font-size: 12px; color: #1f2937; text-shadow: 0 0 3px #fff, 0 0 3px #fff; pointer-events: none; }
.ng-tx-i.rg { font-size: 14px; font-weight: 600; color: #57534e; }
.ng-tx-i.rt { color: #e11d48; font-size: 11px; transform: translate(8px, -14px); pointer-events: auto; cursor: pointer; }
</style>
