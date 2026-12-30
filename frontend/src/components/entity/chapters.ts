import { fetchAllChaptersBrief } from '@/api/brief'
import type { Chapter } from './schemaStore'

const cache = new Map<string, { at: number; rows: Chapter[] }>()
/** 某本书的章节（摘要：章号、标题、字数，没有章纲全文和正文），30 秒内复用。 */
export async function loadChapters(w: string, book: string | null, force = false): Promise<Chapter[]> {
  if (!book) return []
  const k = w + book
  const hit = cache.get(k)
  if (!force && hit && Date.now() - hit.at < 30000) return hit.rows
  const rows: Chapter[] = await fetchAllChaptersBrief(w, book)
  cache.set(k, { at: Date.now(), rows })
  return rows
}
