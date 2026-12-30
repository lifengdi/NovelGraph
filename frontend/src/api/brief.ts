// 列表接口的"摘要模式"类型与取数工具：列表只拿短字段 + 预览，长文本（章纲、伏笔说明、设定档案）点开再取单条。
// 约定：*_preview 只用来显示，绝不能当原文写回（编辑前先 GET 单条取全文）。
import { api } from './client'

/** GET /chapters?fields=brief 的一行（没有 outline / hook / requirements / 正文）。 */
export interface ChapterBrief {
  id: string
  book_id: string
  volume: number | null
  no: number
  title: string | null
  pov_entity: string | null
  target_words: number | null
  word_count: number | null
  key_version: number | null
  version: number
  updated_at: string
  has_body: boolean
  /** 章纲前 120 字，仅用于显示 */
  outline_preview?: string | null
  /** 章纲全文长度；大于预览长度说明被截断 */
  outline_len?: number
  hook_preview?: string | null
}
export interface Paged<T> { items: T[]; total: number; limit: number; offset: number }

/** GET /entities?fields=brief 的一行（没有 profile / secret / attrs，summary 最多 120 字）。 */
export interface EntityBrief {
  id: string
  type: string
  name: string
  aliases: string[]
  summary: string | null
  tags: string[]
  version: number
}

/** 预览是否被截断（前端只显示"…"，不拿来当原文）。 */
export const truncated = (preview: string | null | undefined, len: number | null | undefined) => !!preview && (len ?? 0) > preview.length

type Q = Record<string, string | number | boolean | null | undefined>

/** 章节摘要，分页。 */
export const fetchChapterPage = (w: string, query: Q, signal?: AbortSignal) =>
  api.get<Paged<ChapterBrief>>(`/worlds/${w}/chapters`, { query: { fields: 'brief', paged: 1, ...query }, quiet: true, signal })

/** 某本书（或全世界）全部章节的摘要，按页取完（每页 500）。只用于下拉、范围、章号这类需要整本名单的地方。 */
// 用 fields=min（只有章号、标题、卷、字数），不带章纲预览，300 章约 30KB
export async function fetchAllChaptersBrief(w: string, book?: string | null): Promise<ChapterBrief[]> {
  const out: ChapterBrief[] = []
  for (let offset = 0; ; offset += 500) {
    const p = await api.get<Paged<ChapterBrief>>(`/worlds/${w}/chapters`, { query: { fields: 'min', paged: 1, book: book ?? undefined, limit: 500, offset }, quiet: true })
    out.push(...p.items)
    if (!p.items.length || out.length >= p.total) break
  }
  return out
}

/** 全部设定的名单（brief），用游标 after 取完。 */
export async function fetchAllEntitiesBrief(w: string, query: Q = {}, maxPages = 20): Promise<EntityBrief[]> {
  const out: EntityBrief[] = []
  let after: string | undefined
  for (let i = 0; i < maxPages; i++) {
    const page = await api.get<EntityBrief[]>(`/worlds/${w}/entities`, { query: { ...query, fields: 'brief', limit: 500, after }, quiet: true })
    out.push(...page)
    if (page.length < 500) break
    after = page[page.length - 1].id
  }
  return out
}

/** 某本书的最大章号（分页取总数，再取最后一条），没有章节返回 null。 */
export async function lastChapterNo(w: string, book?: string | null): Promise<number | null> {
  const head = await fetchChapterPage(w, { book: book ?? undefined, limit: 1 })
  if (!head.total) return null
  const last = head.total === 1 ? head : await fetchChapterPage(w, { book: book ?? undefined, limit: 1, offset: head.total - 1 })
  return last.items[0]?.no ?? null
}

/** 世界里有没有任何一章已有正文：摘要分页，找到就停（通常第一页就够）。 */
export async function anyChapterHasBody(w: string): Promise<boolean> {
  for (let offset = 0; ; offset += 100) {
    const p = await fetchChapterPage(w, { limit: 100, offset })
    if (p.items.some((c) => c.has_body)) return true
    if (offset + 100 >= p.total) return false
  }
}
