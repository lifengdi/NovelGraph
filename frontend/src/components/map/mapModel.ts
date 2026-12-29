// 地图要素的数据约定与纯函数（可单测）。坐标一律是底图像素 [x, y]，原点在左上角，y 向下。
export interface Layer {
  id: string; world_id: string; name: string; width: number; height: number; parent_id: string | null; version: number; image_url: string | null; has_image?: boolean; n_features?: number
}
export type Pt = [number, number]
export interface Feature {
  id: string; layer_id: string; entity_id: string | null; kind: 'point' | 'polyline' | 'polygon'
  coords: unknown; chapters: [number | null, number | null] | null; book_id: string | null
  style: { color?: string; stops?: number[]; [k: string]: unknown } | null; name: string | null; label_pos: Pt | null; version: number
}

const isPt = (p: unknown): p is Pt => Array.isArray(p) && p.length === 2 && typeof p[0] === 'number' && typeof p[1] === 'number'

/** 点要素的坐标：后端接受 [x,y] 或 [[x,y]]。 */
export function pointXY(f: Pick<Feature, 'coords'>): Pt | null {
  const c = f.coords
  if (isPt(c)) return c
  if (Array.isArray(c) && isPt(c[0])) return c[0]
  return null
}
export function lineXY(f: Pick<Feature, 'coords'>): Pt[] {
  return Array.isArray(f.coords) ? (f.coords as unknown[]).filter(isPt) : []
}

/**
 * 路线每一站的到达章节。优先用 style.stops（与 coords 等长）；没有时（例如 AI 的 map_stop 建议只写了 chapters 区间）
 * 把 [from, to) 区间均匀分摊到各站。
 * shortcut: 均匀分摊只是近似，作者在路线面板里改章节后会写入 style.stops。
 */
export function stopChapters(f: Pick<Feature, 'coords' | 'style' | 'chapters'>): number[] {
  const n = lineXY(f).length
  const st = f.style?.stops
  if (Array.isArray(st) && st.length === n && st.every((x) => typeof x === 'number')) return st
  const lo = f.chapters?.[0] ?? 1
  const hi = f.chapters?.[1] ?? lo + n
  if (n <= 1) return n ? [lo] : []
  return Array.from({ length: n }, (_, i) => Math.round(lo + (i * Math.max(hi - 1 - lo, 0)) / (n - 1)))
}

/** 回放：第 n 章时路线走到哪（已到达的站）。 */
export function reached(f: Pick<Feature, 'coords' | 'style' | 'chapters'>, n: number): Pt[] {
  const pts = lineXY(f)
  const ch = stopChapters(f)
  return pts.filter((_, i) => ch[i] <= n)
}

export function centroid(pts: Pt[]): Pt {
  if (!pts.length) return [0, 0]
  return [Math.round(pts.reduce((a, p) => a + p[0], 0) / pts.length), Math.round(pts.reduce((a, p) => a + p[1], 0) / pts.length)]
}
export const samePt = (a: Pt, b: Pt, eps = 1) => Math.abs(a[0] - b[0]) <= eps && Math.abs(a[1] - b[1]) <= eps
export const esc = (s: string | null | undefined) => (s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]!)
