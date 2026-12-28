import { ApiError } from '@/api/client'

export const errText = (e: unknown): string => (e instanceof ApiError ? e.message : (e as Error).message || String(e))

/** 2026-12-28 20:59 */
export const fmtTime = (s?: string | null): string => (s ? new Date(s).toLocaleString('zh-CN', { hour12: false }).replace(/\//g, '-') : '—')

export const fmtBytes = (n?: number | null): string => {
  if (n == null) return '—'
  if (n < 1024) return n + ' B'
  if (n < 1048576) return (n / 1024).toFixed(1) + ' KB'
  if (n < 1073741824) return (n / 1048576).toFixed(1) + ' MB'
  return (n / 1073741824).toFixed(2) + ' GB'
}
