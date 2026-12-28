import { ApiError } from '@/api/client'

export const errText = (e: unknown): string => (e instanceof ApiError ? e.message : (e as Error).message || String(e))

/** 2026-12-28 20:59 */
export const fmtTime = (s?: string | null): string => (s ? new Date(s).toLocaleString('zh-CN', { hour12: false }).replace(/\//g, '-') : '—')

/** "刚刚 / 5 分钟前 / 2 天前" */
export function ago(s?: string | null): string {
  if (!s) return '—'
  const d = (Date.now() - new Date(s).getTime()) / 1000
  if (d < 60) return '刚刚'
  if (d < 3600) return `${Math.floor(d / 60)} 分钟前`
  if (d < 86400) return `${Math.floor(d / 3600)} 小时前`
  if (d < 86400 * 30) return `${Math.floor(d / 86400)} 天前`
  return fmtTime(s).slice(0, 10)
}

/** 从 User-Agent 里粗略认出浏览器和系统。 */
export function uaName(ua?: string | null): string {
  if (!ua) return '未知设备'
  const br = /Edg\//.test(ua) ? 'Edge' : /Chrome\//.test(ua) ? 'Chrome' : /Firefox\//.test(ua) ? 'Firefox' : /Safari\//.test(ua) ? 'Safari' : /curl|python|node/i.test(ua) ? '脚本' : '浏览器'
  const os = /iPad/.test(ua) ? 'iPad' : /iPhone/.test(ua) ? 'iPhone' : /Android/.test(ua) ? 'Android' : /Mac OS X/.test(ua) ? 'macOS' : /Windows/.test(ua) ? 'Windows' : /Linux/.test(ua) ? 'Linux' : ''
  return os ? `${br} · ${os}` : br
}

export const fmtBytes = (n?: number | null): string => {
  if (n == null) return '—'
  if (n < 1024) return n + ' B'
  if (n < 1048576) return (n / 1024).toFixed(1) + ' KB'
  return (n / 1048576).toFixed(1) + ' MB'
}
