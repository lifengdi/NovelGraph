// 章节正文的读写：解密、加密保存、修订密文、409 处理。服务端永远只见密文（crypto.md 第 5 节 AAD）。
import { api, buildHeaders, API_BASE } from '@/api/client'
import { aad, b64d, b64e, bodyHash, openChapterBody, openText, sealChapterBody, sealText, type Dek } from '@/crypto'

export interface Chapter {
  id: string
  world_id: string
  book_id: string
  volume: number | null
  no: number
  title: string | null
  outline: string | null
  hook: string | null
  requirements: string[] | null
  pov_entity: string | null
  target_words: number | null
  world_year: number | null
  word_count: number
  body_rev: number
  body_hash: string | null
  key_version: number | null
  version: number
  has_body: boolean
  updated_at: string
  body_cipher?: string | null
  body_nonce?: string | null
  body_plain?: string | null
  summary_cipher?: string | null
  next_revision_version?: number
}

export const fetchChapter = (w: string, id: string) => api.get<Chapter>(`/worlds/${w}/chapters/${id}`)

/** 解出正文。没有正文 → 空串；加密但没有对应版本 DEK → 抛 NoDek。 */
export class NoDek extends Error {}
export async function readBody(ch: Chapter, encrypted: boolean, dekOf: (kv: number) => Dek | undefined): Promise<string> {
  if (!encrypted) return ch.body_plain ?? ''
  if (!ch.body_cipher || !ch.body_nonce) return ''
  const kv = ch.key_version ?? 1
  const dek = dekOf(kv)
  if (!dek) throw new NoDek(`缺少第 ${kv} 版密钥`)
  return openChapterBody(dek, b64d(ch.body_cipher), b64d(ch.body_nonce), ch.id, ch.book_id, kv, ch.body_rev)
}

export interface SaveFields {
  body_rev: number
  word_count: number
  autosave: boolean
  body_hash?: string
  body_plain?: string
  body_cipher?: string
  body_nonce?: string
  key_version?: number
  revision_cipher?: string
  revision_nonce?: string
}
/** 组装 PUT /chapters/{id}/body 的请求体：加密世界 body_rev+1 重新加密，修订另用 revision AAD 加密一份。 */
export async function buildSave(o: { encrypted: boolean; dek?: Dek; kv: number; ch: Chapter; md: string; words: number; auto: boolean; nextRevision: number }): Promise<SaveFields> {
  const body_rev = o.ch.body_rev + 1
  if (!o.encrypted) return { body_rev, word_count: o.words, autosave: o.auto, body_plain: o.md }
  if (!o.dek) throw new NoDek('没有密钥，不能保存')
  const s = await sealChapterBody(o.dek, o.md, o.ch.id, o.ch.book_id, o.kv, body_rev)
  const rev = await sealText(o.dek, o.md, aad.revision(o.ch.id, o.nextRevision, o.kv))
  return {
    body_rev, word_count: o.words, autosave: o.auto, key_version: o.kv, body_hash: await bodyHash(o.dek, o.md),
    body_cipher: b64e(s.cipher), body_nonce: b64e(s.nonce), revision_cipher: b64e(rev.cipher), revision_nonce: b64e(rev.nonce),
  }
}

export type PutResult =
  | { status: 'ok'; data: Chapter & { revision_version: number | null; next_revision_version: number } }
  | { status: 'conflict'; code: string; message: string }
  | { status: 'offline' }
  | { status: 'error'; message: string; code: string }

/** 直接 fetch（不走 api 的全局 409 弹窗）：409 由编辑器自己打开合并视图。 */
export async function putBody(w: string, id: string, version: number, body: SaveFields): Promise<PutResult> {
  let res: Response
  try {
    res = await fetch(`${API_BASE}/worlds/${w}/chapters/${id}/body`, { method: 'PUT', credentials: 'same-origin', headers: buildHeaders('PUT', { body, version }), body: JSON.stringify(body) })
  } catch {
    return { status: 'offline' }
  }
  if (res.ok) return { status: 'ok', data: await res.json() }
  const j = (await res.json().catch(() => ({}))) as { code?: string; message?: string }
  if (res.status === 409) return { status: 'conflict', code: j.code ?? 'version_conflict', message: j.message ?? '版本冲突' }
  return { status: 'error', code: j.code ?? 'http_' + res.status, message: j.message ?? res.statusText }
}

/** 修订密文：优先按修订 AAD（revision|chapter|version|kv）解；没传修订密文时服务端存的是正文密文，退回按正文 AAD 逐个 body_rev 试。 */
export async function openRevision(row: { chapter_id: string; version: number; body_cipher: string | null; body_nonce: string | null; body_plain: string | null; key_version: number | null }, ch: Chapter, dekOf: (kv: number) => Dek | undefined): Promise<string> {
  if (row.body_plain != null) return row.body_plain
  if (!row.body_cipher || !row.body_nonce) return ''
  const kv = row.key_version ?? 1
  const dek = dekOf(kv)
  if (!dek) throw new NoDek(`缺少第 ${kv} 版密钥`)
  const c = b64d(row.body_cipher)
  const n = b64d(row.body_nonce)
  try {
    return await openText(dek, c, n, aad.revision(row.chapter_id, row.version, kv))
  } catch {
    for (let rev = ch.body_rev; rev >= 0; rev--) {
      try {
        return await openChapterBody(dek, c, n, ch.id, ch.book_id, kv, rev)
      } catch {
        /* 试下一个 */
      }
    }
    throw new Error('这一版修订解不开（可能是密钥轮换前的旧版本）')
  }
}
