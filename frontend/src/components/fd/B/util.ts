import { ApiError, ConflictError } from '@/api/client'

export const errText = (e: unknown): string =>
  e instanceof ConflictError ? '数据已被别人修改，请刷新后再试' : e instanceof ApiError ? e.message : (e as Error).message || String(e)

/** 把后端时间串显示成 2026-12-28 20:59 */
export const fmtTime = (s?: string | null): string => (s ? new Date(s).toLocaleString('zh-CN', { hour12: false }).replace(/\//g, '-') : '—')

export const deepEq = (a: unknown, b: unknown): boolean => JSON.stringify(a) === JSON.stringify(b)
