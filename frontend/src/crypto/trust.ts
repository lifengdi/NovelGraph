// 本机记住"已核对的所有者安全码"（N8），存 IndexedDB。变化时拦截。
const DB = 'novelgraph'
const STORE = 'trust'

function open(): Promise<IDBDatabase> {
  return new Promise((res, rej) => {
    const r = indexedDB.open(DB, 1)
    r.onupgradeneeded = () => {
      r.result.createObjectStore(STORE)
    }
    r.onsuccess = () => res(r.result)
    r.onerror = () => rej(r.error)
  })
}
async function op<T>(mode: IDBTransactionMode, f: (s: IDBObjectStore) => IDBRequest<T>): Promise<T> {
  const db = await open()
  return new Promise((res, rej) => {
    const rq = f(db.transaction(STORE, mode).objectStore(STORE))
    rq.onsuccess = () => res(rq.result)
    rq.onerror = () => rej(rq.error)
  })
}

export interface TrustRecord {
  fingerprint: string // 40 位十六进制
  checkedAt: number
}
const key = (userId: string, worldId: string) => `${userId}|${worldId}`

export const getTrusted = (userId: string, worldId: string) => op<TrustRecord | undefined>('readonly', (s) => s.get(key(userId, worldId)))
export const setTrusted = (userId: string, worldId: string, fingerprint: string) =>
  op('readwrite', (s) => s.put({ fingerprint, checkedAt: Date.now() } satisfies TrustRecord, key(userId, worldId)))

export type TrustState = 'first_time' | 'ok' | 'changed'
/** 纯函数，便于测试。 */
export function judgeTrust(rec: TrustRecord | undefined, fingerprint: string): TrustState {
  if (!rec) return 'first_time'
  return rec.fingerprint === fingerprint ? 'ok' : 'changed'
}
