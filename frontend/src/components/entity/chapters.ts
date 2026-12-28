import { api } from '@/api/client'
import type { Chapter } from './schemaStore'

const cache = new Map<string, { at: number; rows: Chapter[] }>()
/** 某本书的章节（不含正文），30 秒内复用。 */
export async function loadChapters(w: string, book: string | null, force = false): Promise<Chapter[]> {
  if (!book) return []
  const k = w + book
  const hit = cache.get(k)
  if (!force && hit && Date.now() - hit.at < 30000) return hit.rows
  const rows = await api.get<Chapter[]>(`/worlds/${w}/chapters`, { query: { book, limit: 500 } })
  cache.set(k, { at: Date.now(), rows })
  return rows
}
