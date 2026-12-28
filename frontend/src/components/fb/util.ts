// 章节 / 大纲 / 伏笔页面共用的小工具。
import { ApiError, ConflictError } from '@/api/client'

export const CN = ['一', '二', '三', '四', '五', '六', '七', '八', '九', '十', '十一', '十二', '十三', '十四', '十五', '十六', '十七', '十八', '十九', '二十']
export const cn = (i: number) => CN[i] ?? String(i + 1)

export function errText(e: unknown): string {
  if (e instanceof ConflictError) return '数据已被他人修改，请刷新后重试'
  if (e instanceof ApiError) {
    const d = e.details as { errors?: { loc?: unknown[]; msg?: string }[] }
    const fe = Array.isArray(d?.errors) ? d.errors.map((x) => `${(x.loc ?? []).slice(1).join('.')} ${x.msg ?? ''}`).join('；') : ''
    return e.message + (fe ? '：' + fe : '')
  }
  return (e as Error)?.message ?? String(e)
}

/** [from, to) 区间 → "第 a–b 章"（含两端），to 为空 = 至今。 */
export function rangeText(r: (number | null)[] | null | undefined): string {
  if (!r || r[0] == null) return '—'
  return r[1] == null ? `第 ${r[0]} 章起` : `第 ${r[0]}–${r[1] - 1} 章`
}

export const inRange = (r: (number | null)[] | null | undefined, n: number | null | undefined) =>
  !!r && n != null && (r[0] == null || n >= r[0]) && (r[1] == null || n < r[1])

export const fmtWords = (n: number | null | undefined) => (n == null ? '—' : n >= 10000 ? (n / 10000).toFixed(1) + ' 万' : String(n))
