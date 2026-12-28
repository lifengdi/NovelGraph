// 本地草稿与"最近看到的版本"：原生 IndexedDB，不加依赖。
// 加密世界的草稿用 DEK 加密后存放（AAD = draft|<chapter_id>|<key_version>，只在本机用，不上传）；明文世界直接存文本。
export interface Draft {
  key: string // `${worldId}:${chapterId}`
  at: number // 写入时间（ms）
  baseRev: number // 草稿基于的云端 body_rev
  baseVersion: number // 基于的 chapter.version
  kv: number | null // key_version（加密世界）
  cipher?: string // base64（加密世界）
  nonce?: string
  plain?: string // 明文世界
}
export interface Seen {
  key: string
  bodyRev: number
  bodyHash: string | null
  syncHashes?: string[] // 上次已同步到 AI 的段落哈希（hex）
}

const DB = 'ng_editor'
let dbp: Promise<IDBDatabase> | null = null
function open(): Promise<IDBDatabase> {
  if (!dbp)
    dbp = new Promise((resolve, reject) => {
      const r = indexedDB.open(DB, 1)
      r.onupgradeneeded = () => {
        r.result.createObjectStore('drafts', { keyPath: 'key' })
        r.result.createObjectStore('seen', { keyPath: 'key' })
      }
      r.onsuccess = () => resolve(r.result)
      r.onerror = () => reject(r.error)
    })
  return dbp
}
async function tx<T>(store: 'drafts' | 'seen', mode: IDBTransactionMode, f: (s: IDBObjectStore) => IDBRequest<T>): Promise<T> {
  const db = await open()
  return new Promise((resolve, reject) => {
    const req = f(db.transaction(store, mode).objectStore(store))
    req.onsuccess = () => resolve(req.result)
    req.onerror = () => reject(req.error)
  })
}
export const draftKey = (w: string, c: string) => `${w}:${c}`
export const putDraft = (d: Draft) => tx('drafts', 'readwrite', (s) => s.put(d))
export const getDraft = (k: string) => tx<Draft | undefined>('drafts', 'readonly', (s) => s.get(k))
export const delDraft = (k: string) => tx('drafts', 'readwrite', (s) => s.delete(k))
export const putSeen = (v: Seen) => tx('seen', 'readwrite', (s) => s.put(v))
export const getSeen = (k: string) => tx<Seen | undefined>('seen', 'readonly', (s) => s.get(k))
