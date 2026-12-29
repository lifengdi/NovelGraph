// 关闭正文加密（解除加密，后端迁移 012）。全部解密在浏览器里完成：
//   begin → 逐章、逐修订、事件摘要、状态说明：取密文 → 用 DEK 解密 → 以明文写回 → finish。
// 断点续做：todo 清单只列还剩的密文；中途关掉页面，回来点"继续"即可。还没写回任何明文时可以取消。
import { api } from '@/api/client'
import { aad, b64d, openChapterBody, openText, type Dek } from '@/crypto'
import { countWords } from '@/components/editor/logic'
import { useKeyringStore } from '@/stores/keyring'

interface Row { key_version: number | null }
export interface DecryptTodo {
  encrypt_body: boolean
  decryption: { started_by: string; started_at: string } | null
  key_version: number
  chapters: (Row & { id: string; book_id: string; no: number; title: string | null; body_rev: number })[]
  deleted_chapters: (Row & { id: string; book_id: string; body_rev: number })[]
  revisions: (Row & { chapter_id: string; version: number })[]
  events: (Row & { id: string })[]
  states: (Row & { entity_id: string; chapter_id: string })[]
}
export interface DecryptProgress { done: number; total: number; label: string }

export const decryptCount = (t: DecryptTodo) =>
  t.chapters.length + t.deleted_chapters.length + t.revisions.length + t.events.length + t.states.length

export const fetchDecryptTodo = (w: string) => api.get<DecryptTodo>(`/worlds/${w}/decrypt/todo`)
export const beginDecrypt = (w: string) => api.post(`/worlds/${w}/decrypt/begin`, {})
export const cancelDecrypt = (w: string) => api.post(`/worlds/${w}/decrypt/cancel`, {})
export const finishDecrypt = (w: string) => api.post(`/worlds/${w}/decrypt/finish`, {})

interface Cipher { cipher: string; nonce: string; key_version: number; book_id?: string; body_rev?: number }

export async function runDecrypt(w: string, onProgress: (p: DecryptProgress) => void, signal?: AbortSignal): Promise<void> {
  const ring = useKeyringStore()
  const dek = (v: number | null): Dek => {
    const d = v == null ? undefined : ring.getDek(w, v)
    if (!d) throw new Error(`缺少第 ${v} 版世界密钥：请先解锁加密口令，或确认你持有这个版本的密钥`)
    return d
  }
  const t = await fetchDecryptTodo(w)
  const total = decryptCount(t)
  let done = 0
  const step = (label: string) => onProgress({ done, total, label })
  const get = (kind: string, a: string, b?: string | number) =>
    api.get<Cipher>(`/worlds/${w}/decrypt/cipher/${kind}/${a}`, { query: b == null ? {} : { b: String(b) } })
  const put = (kind: string, a: string, text: string, b?: string | number, extra: Record<string, unknown> = {}) =>
    api.put(`/worlds/${w}/decrypt/${kind}/${a}${b == null ? '' : `?b=${encodeURIComponent(String(b))}`}`, { text, ...extra })
  const stop = () => { if (signal?.aborted) throw new DOMException('已暂停', 'AbortError') }

  for (const c of [...t.chapters, ...t.deleted_chapters]) {
    stop()
    step(`正文 ${'no' in c ? `第 ${c.no} 章` : '（回收站里的章节）'}`)
    const g = await get('chapter', c.id)
    const text = await openChapterBody(dek(g.key_version), b64d(g.cipher), b64d(g.nonce), c.id, g.book_id!, g.key_version, g.body_rev!)
    await put('chapter', c.id, text, undefined, { word_count: countWords(text) })
    done++
  }
  for (const r of t.revisions) {
    stop()
    step(`历史版本（第 ${r.version} 版）`)
    const g = await get('revision', r.chapter_id, r.version)
    const text = await openText(dek(g.key_version), b64d(g.cipher), b64d(g.nonce), aad.revision(r.chapter_id, r.version, g.key_version))
    await put('revision', r.chapter_id, text, r.version)
    done++
  }
  for (const e of t.events) {
    stop()
    step('事件摘要')
    const g = await get('event', e.id)
    await put('event', e.id, await openText(dek(g.key_version), b64d(g.cipher), b64d(g.nonce), aad.eventSummary(e.id, g.key_version)))
    done++
  }
  for (const s of t.states) {
    stop()
    step('人物状态说明')
    const g = await get('state', s.entity_id, s.chapter_id)
    await put('state', s.entity_id, await openText(dek(g.key_version), b64d(g.cipher), b64d(g.nonce), aad.stateNote(s.entity_id, s.chapter_id, g.key_version)), s.chapter_id)
    done++
  }
  onProgress({ done, total, label: '全部转换完成' })
}
