// 设定类型（schemas）与关系类型的缓存：设定库、详情、关系图、设定本共用。
import { defineStore } from 'pinia'
import { computed, ref } from 'vue'
import { api } from '@/api/client'
import type { FieldDef } from '../FormFieldGenerator.vue'

export interface SchemaDef {
  id: string
  type_name: string
  parent: string | null
  rev: number
  n_entities?: number
  body: { group?: string; fields?: (FieldDef & { ref_type?: string; ref?: string })[]; display?: { color?: string } }
}
export interface RelType {
  name: string
  color?: string
  temporal: boolean
  symmetric: boolean
  exclusive: boolean
  src_types: string[]
  dst_types: string[]
  n_relations?: number
}
export interface Chapter {
  id: string
  book_id: string
  no: number
  title: string | null
  world_year: number | null
}

// 演示页的类型配色，schema 没给 display.color 时用
const FALLBACK: Record<string, string> = {
  人物: '#2f6f5e', 种族: '#0f766e', 灵兽: '#65a30d', 势力: '#7c3aed', 地点: '#1d4ed8', 境界: '#0891b2', 灵根: '#0284c7', 功法: '#b45309', 神通: '#d97706',
  法宝: '#be123c', 丹药: '#db2777', 材料: '#a16207', 符箓: '#ca8a04', 阵法: '#4f46e5', 傀儡: '#57534e', 货币: '#854d0e', 大事件: '#475569', 规则: '#991b1b',
}
const GROUP_ORDER = ['角色', '组织与地理', '修炼体系', '物品', '剧情与规则']

export const useSchemaStore = defineStore('entity-schemas', () => {
  const worldId = ref('')
  const schemas = ref<SchemaDef[]>([])
  const relTypes = ref<RelType[]>([])
  const loaded = ref(false)

  async function load(w: string, force = false) {
    if (!force && loaded.value && worldId.value === w) return
    const [s, r] = await Promise.all([api.get<SchemaDef[]>(`/worlds/${w}/schemas`), api.get<RelType[]>(`/worlds/${w}/relation-types`)])
    schemas.value = s
    relTypes.value = r
    worldId.value = w
    loaded.value = true
  }

  const byName = computed(() => Object.fromEntries(schemas.value.map((s) => [s.type_name, s])))
  const typeNames = computed(() => groups.value.flatMap((g) => g.types.map((t) => t.type_name)))
  const groups = computed(() => {
    const m = new Map<string, SchemaDef[]>()
    for (const s of schemas.value) {
      const g = s.body.group || '其他'
      m.set(g, [...(m.get(g) ?? []), s])
    }
    return [...m.entries()]
      .sort((a, b) => (GROUP_ORDER.indexOf(a[0]) + 100) % 100 - (GROUP_ORDER.indexOf(b[0]) + 100) % 100)
      .map(([name, types]) => ({ name, types }))
  })
  const color = (t: string) => byName.value[t]?.body.display?.color || FALLBACK[t] || '#475569'
  /** 含继承的字段（子类型同名字段覆盖父类型）。 */
  function fields(t: string): FieldDef[] {
    const chain: SchemaDef[] = []
    let cur: SchemaDef | undefined = byName.value[t]
    while (cur && chain.length < 10) {
      chain.push(cur)
      cur = cur.parent ? byName.value[cur.parent] : undefined
    }
    const merged = new Map<string, FieldDef>()
    for (const s of chain.reverse()) for (const f of s.body.fields ?? []) merged.set(f.name, { ...f, refType: f.refType ?? f.ref_type ?? f.ref })
    return [...merged.values()]
  }
  const relColor = (t: string) => relTypes.value.find((r) => r.name === t)?.color || '#94a3b8'
  const isSym = (t: string) => !!relTypes.value.find((r) => r.name === t)?.symmetric

  return { schemas, relTypes, loaded, groups, typeNames, load, color, fields, relColor, isSym, byName }
})

/** [from, to) 区间 → "第 a–b 章"（含两端；to 为空表示至今）。 */
export function chapText(r: (number | null)[] | null | undefined): string {
  if (!r) return '全书'
  const [a, b] = r
  return `第 ${a ?? 1}–${b == null ? '至今' : b - 1} 章`
}
export const inRange = (r: (number | null)[] | null | undefined, n: number) => !r || ((r[0] == null || r[0] <= n) && (r[1] == null || n < r[1]))

/** 后端 400 的 details.errors 是 [{field, message}]；返回字段 → 提示。 */
export function fieldErrors(e: unknown): Record<string, string> {
  const errs = (e as { details?: { errors?: unknown } }).details?.errors
  const out: Record<string, string> = {}
  if (Array.isArray(errs)) for (const x of errs as { field?: string; message?: string }[]) if (x?.field) out[x.field] = x.message ?? '不合法'
  return out
}
export function errText(e: unknown): string {
  const fe = Object.entries(fieldErrors(e))
  return ((e as Error).message ?? String(e)) + (fe.length ? '：' + fe.map(([k, v]) => `${k} ${v}`).join('；') : '')
}
