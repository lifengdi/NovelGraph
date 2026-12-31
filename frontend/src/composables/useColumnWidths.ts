// 表格列宽可拖动：拖表头右边缘调整，按 storeKey 记在本机；双击把手恢复这一列的默认宽度，键盘左右键每次 ±10px。
// 没手动调过 flexKey 那一列时，它占满剩余宽度（表格至少 100% 宽）。
// 用法：表格加 class="rs-table" ref="<tableRef>" :style="{ width: tableWidth }"，<colgroup> 每列 :style="colStyle(c)"，
//      表头 <th> 里放 <span class="rs-grip" … @pointerdown="startDrag($event, i)" @dblclick="setWidth(c.key, null)" />。
import { computed, reactive, useTemplateRef, watch, type Ref } from 'vue'

export interface ResizableCol { key: string; name: string; w: number }

const MIN_W = 60

/** tableRef：模板里 <table ref="…"> 的名字 */
export function useColumnWidths(columns: Ref<ResizableCol[]>, storeKey: () => string, flexKey: string, tableRef: string) {
  const widths = reactive<Record<string, number>>({})
  const table = useTemplateRef<HTMLTableElement>(tableRef)

  function load() {
    for (const k of Object.keys(widths)) delete widths[k]
    try {
      for (const [k, v] of Object.entries(JSON.parse(localStorage.getItem(storeKey()) || '{}'))) if (Number.isFinite(v)) widths[k] = Math.max(MIN_W, v as number)
    } catch { /* 存的内容坏了就用默认宽度 */ }
  }
  watch(storeKey, load, { immediate: true })
  function save() {
    try {
      if (Object.keys(widths).length) localStorage.setItem(storeKey(), JSON.stringify(widths))
      else localStorage.removeItem(storeKey())
    } catch { /* 本机存储不可用：只在这次有效 */ }
  }

  const sum = computed(() => columns.value.reduce((n, c) => n + (widths[c.key] ?? c.w), 0))
  const flex = computed(() => widths[flexKey] == null)
  const cssW = (px: number, fill: boolean) => (fill ? `max(100%, ${px}px)` : `${px}px`)
  const tableWidth = computed(() => cssW(sum.value, flex.value))
  const colStyle = (c: ResizableCol) => ({ width: c.key === flexKey && flex.value ? 'auto' : (widths[c.key] ?? c.w) + 'px' })
  const customized = computed(() => Object.keys(widths).length > 0)

  function setWidth(key: string, w: number | null) {
    if (w == null) delete widths[key]
    else widths[key] = Math.max(MIN_W, Math.round(w))
    save()
  }
  function resetWidths() {
    for (const k of Object.keys(widths)) delete widths[k]
    save()
  }
  function startDrag(e: PointerEvent, i: number) {
    if (e.button) return
    e.preventDefault()
    e.stopPropagation()
    const h = e.currentTarget as HTMLElement
    const t = table.value
    if (!t) return
    const c = columns.value[i]
    const col = t.querySelectorAll('col')[i] as HTMLElement
    const from = (h.parentElement as HTMLElement).offsetWidth
    const rest = sum.value - (widths[c.key] ?? c.w)
    const fill = flex.value && c.key !== flexKey
    let w = from
    h.setPointerCapture(e.pointerId)
    h.classList.add('on')
    // 拖动中直接改 DOM，松手才写回状态：行多时不用每一帧重渲染整张表
    const move = (ev: PointerEvent) => {
      w = Math.max(MIN_W, Math.round(from + ev.clientX - e.clientX))
      col.style.width = w + 'px'
      t.style.width = cssW(rest + w, fill)
    }
    const end = () => {
      h.removeEventListener('pointermove', move)
      h.removeEventListener('pointerup', end)
      h.removeEventListener('pointercancel', end)
      h.classList.remove('on')
      if (w !== from) setWidth(c.key, w)
    }
    h.addEventListener('pointermove', move)
    h.addEventListener('pointerup', end)
    h.addEventListener('pointercancel', end)
  }
  function nudge(e: KeyboardEvent, key: string, d: number) {
    setWidth(key, ((e.currentTarget as HTMLElement).parentElement as HTMLElement).offsetWidth + d)
  }

  return { widths, tableWidth, colStyle, customized, setWidth, resetWidths, startDrag, nudge }
}
