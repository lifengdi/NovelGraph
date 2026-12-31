import { defineStore } from 'pinia'
import { computed, ref } from 'vue'
import { api, ApiError } from '@/api/client'
import type { Book, Member, Role, World } from '@/api/types'
import { b64d, fingerprintHex, formatFingerprint, getTrusted, judgeTrust, loadDek, newDekBytes, setTrusted, unwrapDekRaw, wrapDekFor, WrapError, type WorldKeyRow } from '@/crypto'
import { useKeyringStore } from './keyring'
import { useSessionStore } from './session'

export type KeyState =
  | 'idle'
  | 'locked' // 还没解锁加密口令
  | 'loading'
  | 'ready'
  | 'waiting_owner' // 没有 world_key：等待所有者授权正文
  | 'verify_owner' // 第一次进入：要核对所有者安全码
  | 'owner_changed' // 所有者安全码变了：拦截
  | 'error'
  | 'plain' // 世界没开正文加密

export const useWorldStore = defineStore('world', () => {
  const worlds = ref<World[]>([])
  const current = ref<World | null>(null)
  const books = ref<Book[]>([])
  const bookId = ref<string | null>(null)
  const keyState = ref<KeyState>('idle')
  const keyError = ref('')
  const ownerCheck = ref<{ name: string; fingerprint: string; expected?: string } | null>(null)
  const booksUnavailable = ref(false)
  let pendingRows: WorldKeyRow[] = []

  const role = computed<Role | null>(() => current.value?.role ?? null)
  const isOwner = computed(() => role.value === 'owner')
  const canWrite = computed(() => role.value === 'owner' || role.value === 'editor')
  const keyVersion = computed(() => current.value?.key_version ?? 1)
  const rotating = computed(() => !!current.value?.rotation || !!current.value?.rotation_required)
  const book = computed(() => books.value.find((b) => b.id === bookId.value) ?? null)

  async function loadWorlds() {
    worlds.value = await api.get<World[]>('/worlds')
    return worlds.value
  }

  async function loadBooks(w: string) {
    try {
      books.value = await api.get<Book[]>(`/worlds/${w}/books`, { quiet: true })
      booksUnavailable.value = false
    } catch (e) {
      // 领域模块的 books 接口可能还没好
      if (e instanceof ApiError && (e.status === 404 || e.status === 405)) {
        books.value = []
        booksUnavailable.value = true
      } else throw e
    }
    const saved = localStorage.getItem(`ng_book_${w}`)
    bookId.value = books.value.find((b) => b.id === saved)?.id ?? books.value[0]?.id ?? null
  }

  function selectBook(id: string) {
    bookId.value = id
    if (current.value) localStorage.setItem(`ng_book_${current.value.id}`, id)
  }

  /** 进入世界：取世界、书、世界密钥；解锁后验签解包出各版本 DEK。 */
  async function enter(w: string) {
    if (current.value?.id !== w) {
      current.value = null
      books.value = []
      bookId.value = null
      keyState.value = 'idle'
    }
    const [world] = await Promise.all([api.get<World>(`/worlds/${w}`), loadBooks(w)])
    current.value = world
    localStorage.setItem('ng_last_world', w)
    await loadKeys()
  }

  async function loadKeys() {
    const w = current.value
    const ring = useKeyringStore()
    if (!w) return
    if (!w.encrypt_body) {
      keyState.value = 'plain'
      return
    }
    if (ring.locked) {
      keyState.value = 'locked'
      return
    }
    keyState.value = 'loading'
    try {
      pendingRows = await api.get<WorldKeyRow[]>(`/worlds/${w.id}/keys/me`)
      if (!pendingRows.length) {
        keyState.value = 'waiting_owner'
        return
      }
      await verifyAndUnwrap()
    } catch (e) {
      keyState.value = 'error'
      keyError.value = (e as Error).message
    }
  }

  /** N8：所有者（包裹者）的安全码要和本机记住的一致；自己包裹自己（所有者本人）免核对。 */
  async function verifyAndUnwrap() {
    const w = current.value!
    const ring = useKeyringStore()
    const me = useSessionStore().user!
    const keys = ring.getKeys()!
    const foreign = pendingRows.find((r) => r.wrapped_by !== me.id)
    if (foreign) {
      const fp = await fingerprintHex(b64d(foreign.wrapper_ecdh_pub), b64d(foreign.wrapper_sign_pub))
      const rec = await getTrusted(me.id, w.id)
      const st = judgeTrust(rec, fp)
      if (st !== 'ok') {
        ownerCheck.value = { name: foreign.wrapper_name, fingerprint: formatFingerprint(fp), expected: rec ? formatFingerprint(rec.fingerprint) : undefined }
        keyState.value = st === 'first_time' ? 'verify_owner' : 'owner_changed'
        return
      }
    }
    try {
      for (const row of pendingRows) {
        const raw = await unwrapDekRaw({ row, worldId: w.id, userId: me.id, ecdhPriv: keys.ecdhPriv })
        ring.setDek(w.id, row.key_version, await loadDek(raw))
      }
      keyState.value = 'ready'
    } catch (e) {
      keyState.value = 'error'
      keyError.value = e instanceof WrapError ? e.message : '解包失败：' + (e as Error).message
    }
  }

  /** 用户确认已与所有者核对过安全码（带外）。 */
  async function confirmOwner() {
    const w = current.value!
    const me = useSessionStore().user!
    const foreign = pendingRows.find((r) => r.wrapped_by !== me.id)!
    const fp = await fingerprintHex(b64d(foreign.wrapper_ecdh_pub), b64d(foreign.wrapper_sign_pub))
    await setTrusted(me.id, w.id, fp)
    ownerCheck.value = null
    await verifyAndUnwrap()
  }

  /** 创建世界：POST /worlds → 生成 DEK、给自己包裹签名、POST /worlds/{w}/keys（key_version=1）→ 建第一本书。 */
  async function createWorld(p: { name: string; description?: string; genre?: string; encrypt_body: boolean; preset: 'xianxia' | 'blank'; calendar?: Record<string, unknown>; firstBook?: string }) {
    const { firstBook, ...body } = p
    const w = await api.post<World>('/worlds', body)
    if (w.encrypt_body) await grantSelfKey(w)
    if (firstBook?.trim()) {
      try {
        await createBook(w.id, firstBook.trim(), 1)
      } catch (e) {
        if (!(e instanceof ApiError && (e.status === 404 || e.status === 405))) throw e
      }
    }
    await loadWorlds()
    return w
  }

  async function grantSelfKey(w: World) {
    const ring = useKeyringStore()
    const keys = ring.getKeys()
    const me = useSessionStore().user
    if (!keys || !me) throw new Error('请先解锁加密口令')
    const raw = newDekBytes()
    const copy = raw.slice()
    const req = await wrapDekFor({
      dekRaw: copy,
      worldId: w.id,
      userId: me.id,
      keyVersion: 1,
      recipientKeyNo: keys.keyNo,
      recipientEcdhPub: keys.ecdhPub,
      wrapperSignPriv: keys.signPriv,
      wrapperKeyNo: keys.keyNo,
      wrapperFingerprint: ring.fingerprint!,
    })
    copy.fill(0)
    await api.post(`/worlds/${w.id}/keys`, req)
    ring.setDek(w.id, 1, await loadDek(raw))
  }

  async function createBook(w: string, name: string, seq?: number, summary?: string) {
    const b = await api.post<Book>(`/worlds/${w}/books`, { name, seq: seq ?? books.value.length + 1, summary })
    if (current.value?.id === w) {
      books.value = [...books.value, b]
      selectBook(b.id)
    }
    return b
  }

  /** 改书名、顺序、简介（If-Match 当前版本；冲突时 client 弹合并提示）。 */
  async function updateBook(id: string, patch: { name?: string; seq?: number; summary?: string | null }) {
    const w = current.value!.id
    const cur = books.value.find((x) => x.id === id)
    if (!cur) throw new Error('这本书已经不在了，请刷新')
    const b = await api.put<Book>(`/worlds/${w}/books/${id}`, patch, { version: cur.version })
    books.value = books.value.map((x) => (x.id === id ? { ...x, ...b } : x)).sort((x, y) => x.seq - y.seq)
    return b
  }

  /** 删除书：书里的章节一起进回收站（可在回收站整本恢复）。删的是当前书时切到剩下的第一本。 */
  async function deleteBook(id: string) {
    const w = current.value!.id
    const cur = books.value.find((x) => x.id === id)
    if (!cur) throw new Error('这本书已经不在了，请刷新')
    const r = await api.del<{ ok: boolean; chapters: number }>(`/worlds/${w}/books/${id}`, { version: cur.version })
    books.value = books.value.filter((x) => x.id !== id)
    if (bookId.value === id) {
      const next = books.value[0]?.id ?? null
      if (next) selectBook(next)
      else {
        bookId.value = null
        localStorage.removeItem(`ng_book_${w}`)
      }
    }
    return r
  }

  async function members(w: string) {
    return api.get<Member[]>(`/worlds/${w}/members`)
  }

  function leave() {
    current.value = null
    books.value = []
    bookId.value = null
    keyState.value = 'idle'
  }

  return {
    worlds, current, books, bookId, book, keyState, keyError, ownerCheck, booksUnavailable, role, isOwner, canWrite, keyVersion, rotating,
    loadWorlds, loadBooks, selectBook, enter, loadKeys, confirmOwner, createWorld, createBook, updateBook, deleteBook, members, leave,
  }
})
