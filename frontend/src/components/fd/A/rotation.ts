// 密钥轮换（02 文档 6.2；对照演示页 rotateKey）。全部在浏览器里完成，服务端只见密文：
//   begin → 生成 DEK' 并给自己包裹暂存（key_version = to_version）→ 逐章 / 修订 / 事件 / 状态重加密 → 给成员包裹 DEK' → finish。
// 断点续做：DEK' 暂存在所有者自己的 world_key（to_version 那一行），刷新后 /keys/me 能取回；todo 清单只含还没换的密文。
import { api, ApiError } from '@/api/client'
import type { World } from '@/api/types'
import { aad, b64d, b64e, bodyHash, loadDek, newDekBytes, openChapterBody, openSummary, openText, paragraphHashes, sealChapterBody, sealSummary, sealText, type Dek } from '@/crypto'
import { putBody, type Chapter } from '@/components/editor/chapterIo'
import { countWords, hexToB64 } from '@/components/editor/logic'
import { useKeyringStore } from '@/stores/keyring'
import { grantMember, grantSelf, unwrapOwn, type MemberEx } from './keys'

export interface Todo {
  to_version: number | null
  chapters?: { id: string; book_id: string; version: number; body_rev: number; key_version: number | null }[]
  revisions?: { chapter_id: string; version: number; key_version: number }[]
  events?: { id: string; version: number }[]
  states?: { entity_id: string; chapter_id: string }[]
  members_without_key?: { user_id: string }[]
}

export type Phase = 'chapters' | 'revisions' | 'events' | 'states' | 'members' | 'finish'
export interface Progress {
  phase: Phase
  done: number
  total: number
  /** 当前正在处理的对象，给人看。 */
  label: string
  /** 四类密文各自 已完成 / 总数。 */
  parts: Record<'chapters' | 'revisions' | 'events' | 'states', { done: number; total: number }>
}

export class RotationError extends Error {
  constructor(message: string, public code = 'rotation') {
    super(message)
  }
}

export const todoCount = (t: Todo) => (t.chapters?.length ?? 0) + (t.revisions?.length ?? 0) + (t.events?.length ?? 0) + (t.states?.length ?? 0)

// ---------- 纯加解密（可单测）----------
interface Sealed { cipher: string; nonce: string }
const pack = (s: { cipher: Uint8Array; nonce: Uint8Array }): Sealed => ({ cipher: b64e(s.cipher), nonce: b64e(s.nonce) })

export async function reencryptEventSummary(oldDek: Dek, newDek: Dek, id: string, oldKv: number, newKv: number, cipher: string, nonce: string): Promise<Sealed> {
  const text = await openText(oldDek, b64d(cipher), b64d(nonce), aad.eventSummary(id, oldKv))
  return pack(await sealText(newDek, text, aad.eventSummary(id, newKv)))
}
export async function reencryptStateNote(oldDek: Dek, newDek: Dek, entityId: string, chapterId: string, oldKv: number, newKv: number, cipher: string, nonce: string): Promise<Sealed> {
  const text = await openText(oldDek, b64d(cipher), b64d(nonce), aad.stateNote(entityId, chapterId, oldKv))
  return pack(await sealText(newDek, text, aad.stateNote(entityId, chapterId, newKv)))
}
/** 修订密文：优先按修订 AAD 解；服务端在没传修订密文时存的是正文密文，退回按正文 AAD 逐个 body_rev 试。 */
export async function reencryptRevision(
  oldDek: Dek, newDek: Dek, ch: { id: string; book_id: string; body_rev: number }, ver: number, oldKv: number, newKv: number, cipher: string, nonce: string,
): Promise<Sealed> {
  let text: string | null = null
  try {
    text = await openText(oldDek, b64d(cipher), b64d(nonce), aad.revision(ch.id, ver, oldKv))
  } catch {
    for (let rev = ch.body_rev; rev >= 0 && text === null; rev--) {
      try {
        text = await openChapterBody(oldDek, b64d(cipher), b64d(nonce), ch.id, ch.book_id, oldKv, rev)
      } catch {
        /* 试下一个 */
      }
    }
  }
  if (text === null) throw new RotationError(`第 ${ver} 版修订解不开（章节 ${ch.id}）`, 'revision_undecryptable')
  return pack(await sealText(newDek, text, aad.revision(ch.id, ver, newKv)))
}
export async function reencryptSummary(oldDek: Dek, newDek: Dek, chapterId: string, oldKv: number, newKv: number, blob: string): Promise<string> {
  const text = await openSummary(oldDek, b64d(blob), chapterId, oldKv)
  return b64e(await sealSummary(newDek, text, chapterId, newKv))
}

// ---------- 流程 ----------
const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms))

export async function fetchTodo(w: string): Promise<Todo> {
  return api.get<Todo>(`/worlds/${w}/rotation/todo`)
}

/** 开始轮换：先确认拿得到旧密钥，再 begin；DEK' 暂存给自己；暂存失败就取消，不留半截。返回新版本号。 */
export async function beginRotation(world: World): Promise<number> {
  const ring = useKeyringStore()
  if (ring.locked) throw new RotationError('加密口令还没解锁')
  if (!ring.getDek(world.id, world.key_version)) throw new RotationError('本机没有当前版本的世界密钥，无法重新加密。请先解锁并核对所有者安全码')
  const { to_version } = await api.post<{ to_version: number }>(`/worlds/${world.id}/rotation/begin`)
  const raw = newDekBytes()
  try {
    try {
      await grantSelf(world.id, to_version, raw)
    } catch (e) {
      await api.post(`/worlds/${world.id}/rotation/cancel`).catch(() => undefined)
      throw e
    }
    ring.setDek(world.id, to_version, await loadDek(raw))
  } finally {
    raw.fill(0)
  }
  return to_version
}

/** 取新版本 DEK：内存里有就用；没有就从暂存的 world_key 取回（刷新页面后）。 */
export async function ensureNewDek(worldId: string, toVersion: number): Promise<Dek> {
  const ring = useKeyringStore()
  const have = ring.getDek(worldId, toVersion)
  if (have) return have
  const raw = await unwrapOwn(worldId, toVersion).catch(() => {
    throw new RotationError('找不到新版本密钥的暂存（可能是另一位所有者发起的轮换）。在还没重加密任何数据时可以取消后重新发起', 'no_new_dek')
  })
  const dek = await loadDek(raw)
  ring.setDek(worldId, toVersion, dek)
  return dek
}

async function pool<T>(items: T[], n: number, f: (x: T) => Promise<void>, signal: AbortSignal) {
  let i = 0
  const run = async () => {
    while (i < items.length) {
      if (signal.aborted) throw new RotationError('已暂停', 'aborted')
      const x = items[i++]!
      await f(x)
    }
  }
  await Promise.all(Array.from({ length: Math.min(n, items.length) }, run))
}

async function fetchChapterFull(w: string, id: string) {
  return api.get<Chapter>(`/worlds/${w}/chapters/${id}`, { quiet: true })
}

/** 一章：正文（PUT /chapters/{id}/body，If-Match，key_version = to_version）、段落哈希、摘要。 */
async function rotateChapter(w: string, id: string, newKv: number, newDek: Dek, getOld: (kv: number) => Dek | undefined) {
  for (let attempt = 0; attempt < 4; attempt++) {
    const ch = await fetchChapterFull(w, id)
    const oldKv = ch.key_version ?? 1
    if (oldKv === newKv) return // 已经是新版本（别处或上次已经换过）
    const oldDek = getOld(oldKv)
    if (!oldDek) throw new RotationError(`本机没有第 ${oldKv} 版密钥，无法重加密章节「${ch.title ?? ch.no}」`, 'no_old_dek')
    if (ch.body_cipher && ch.body_nonce && oldKv !== newKv) {
      const md = await openChapterBody(oldDek, b64d(ch.body_cipher), b64d(ch.body_nonce), ch.id, ch.book_id, oldKv, ch.body_rev)
      const s = await sealChapterBody(newDek, md, ch.id, ch.book_id, newKv, ch.body_rev)
      // 服务端若因内容哈希变化而留一份修订，要用修订 AAD（revision|章节|版本|kv）加密，版本取下一个修订号
      const nextRev = ch.next_revision_version ?? 1
      const rev = await sealText(newDek, md, aad.revision(ch.id, nextRev, newKv))
      const r = await putBody(w, id, ch.version, {
        body_rev: ch.body_rev,
        word_count: countWords(md),
        autosave: true,
        key_version: newKv,
        body_hash: await bodyHash(newDek, md),
        body_cipher: b64e(s.cipher),
        body_nonce: b64e(s.nonce),
        revision_cipher: b64e(rev.cipher),
        revision_nonce: b64e(rev.nonce),
      })
      if (r.status === 'conflict') {
        await sleep(200 * (attempt + 1))
        continue // 别处改了这一章：重新取、重新加密
      }
      if (r.status !== 'ok') throw new RotationError(`重加密章节「${ch.title ?? ch.no}」失败：${r.status === 'error' ? r.message : '网络不通'}`, 'put_body')
      // 段落哈希是用 K_hash 算的，换密钥后要重算，否则同步 / 对比会全部判为改动
      await api.put(`/worlds/${w}/chapters/${id}/para-hash`, { hashes: (await paragraphHashes(newDek, md)).map(hexToB64), version: ch.body_rev }, { quiet: true }).catch(() => undefined)
    }
    if (ch.summary_cipher) {
      const blob = await reencryptSummary(oldDek, newDek, ch.id, oldKv, newKv, ch.summary_cipher)
      await api.put(`/worlds/${w}/rotation/chapters/${id}/summary`, { cipher: blob, key_version: newKv })
    }
    return
  }
  throw new RotationError('这一章一直被别处修改，重加密没有成功，请稍后再试', 'conflict')
}

interface RunOpts {
  world: World
  onProgress: (p: Progress) => void
  signal: AbortSignal
}

/** 把 todo 里所有密文换成新版本。可重复调用（断点续做）：每次都从服务端 todo 起步。 */
export async function reencryptAll(o: RunOpts): Promise<void> {
  const { world, signal } = o
  const ring = useKeyringStore()
  const w = world.id
  const first = await fetchTodo(w)
  if (first.to_version == null) throw new RotationError('当前没有进行中的轮换')
  const tv = first.to_version
  const newDek = await ensureNewDek(w, tv)
  const getOld = (kv: number) => ring.getDek(w, kv)
  const parts = {
    chapters: { done: 0, total: first.chapters?.length ?? 0 },
    revisions: { done: 0, total: first.revisions?.length ?? 0 },
    events: { done: 0, total: first.events?.length ?? 0 },
    states: { done: 0, total: first.states?.length ?? 0 },
  }
  const emit = (phase: Phase, label: string) => {
    const t = Object.values(parts)
    o.onProgress({ phase, label, done: t.reduce((a, b) => a + b.done, 0), total: t.reduce((a, b) => a + b.total, 0), parts: JSON.parse(JSON.stringify(parts)) })
  }
  emit('chapters', '准备中…')

  // 1. 章节（正文 + 摘要）
  const chapterInfo = new Map<string, { id: string; book_id: string; body_rev: number }>()
  for (const c of first.chapters ?? []) chapterInfo.set(c.id, c)
  await pool(first.chapters ?? [], 3, async (c) => {
    emit('chapters', `章节 ${c.id.slice(0, 8)}`)
    await rotateChapter(w, c.id, tv, newDek, getOld)
    parts.chapters.done++
    emit('chapters', `章节 ${c.id.slice(0, 8)}`)
  }, signal)

  // 2. 修订（服务端每次最多给 2000 条：循环到清空，没有进展就报错，避免死循环）
  let todo = await fetchTodo(w)
  let guard = 0
  while ((todo.revisions?.length ?? 0) > 0) {
    const revs = todo.revisions!
    if (revs.length > parts.revisions.total - parts.revisions.done) parts.revisions.total = parts.revisions.done + revs.length
    await pool(revs, 4, async (r) => {
      emit('revisions', `修订 ${r.chapter_id.slice(0, 8)} v${r.version}`)
      const row = await api.get<{ body_cipher: string | null; body_nonce: string | null; key_version: number | null }>(`/worlds/${w}/chapters/${r.chapter_id}/revisions/${r.version}`, { quiet: true })
      if (row.body_cipher && row.body_nonce) {
        const oldKv = row.key_version ?? r.key_version
        const oldDek = getOld(oldKv)
        if (!oldDek) throw new RotationError(`本机没有第 ${oldKv} 版密钥，无法重加密修订`, 'no_old_dek')
        let info = chapterInfo.get(r.chapter_id)
        if (!info) {
          const c = await fetchChapterFull(w, r.chapter_id)
          info = { id: c.id, book_id: c.book_id, body_rev: c.body_rev }
          chapterInfo.set(r.chapter_id, info)
        }
        const s = await reencryptRevision(oldDek, newDek, info, r.version, oldKv, tv, row.body_cipher, row.body_nonce)
        await api.put(`/worlds/${w}/rotation/revisions/${r.chapter_id}/${r.version}`, { cipher: s.cipher, nonce: s.nonce, key_version: tv })
      }
      parts.revisions.done++
      emit('revisions', `修订 ${r.chapter_id.slice(0, 8)} v${r.version}`)
    }, signal)
    const next = await fetchTodo(w)
    if ((next.revisions?.length ?? 0) >= revs.length && ++guard > 2) throw new RotationError('修订重加密没有进展，请检查后重试', 'stuck')
    todo = next
  }

  // 3. 事件摘要
  await pool(todo.events ?? first.events ?? [], 4, async (e) => {
    emit('events', `事件 ${e.id.slice(0, 8)}`)
    const row = await api.get<{ summary_cipher: string; summary_nonce: string; key_version: number }>(`/worlds/${w}/rotation/events/${e.id}`, { quiet: true })
    const oldDek = getOld(row.key_version)
    if (!oldDek) throw new RotationError(`本机没有第 ${row.key_version} 版密钥，无法重加密事件摘要`, 'no_old_dek')
    const s = await reencryptEventSummary(oldDek, newDek, e.id, row.key_version, tv, row.summary_cipher, row.summary_nonce)
    await api.put(`/worlds/${w}/rotation/events/${e.id}`, { cipher: s.cipher, nonce: s.nonce, key_version: tv })
    parts.events.done++
    emit('events', `事件 ${e.id.slice(0, 8)}`)
  }, signal)

  // 4. 状态说明
  await pool(todo.states ?? first.states ?? [], 4, async (s0) => {
    emit('states', `状态 ${s0.entity_id.slice(0, 8)}`)
    const row = await api.get<{ note_cipher: string; note_nonce: string; key_version: number }>(`/worlds/${w}/rotation/states/${s0.entity_id}/${s0.chapter_id}`, { quiet: true })
    const oldDek = getOld(row.key_version)
    if (!oldDek) throw new RotationError(`本机没有第 ${row.key_version} 版密钥，无法重加密状态说明`, 'no_old_dek')
    const s = await reencryptStateNote(oldDek, newDek, s0.entity_id, s0.chapter_id, row.key_version, tv, row.note_cipher, row.note_nonce)
    await api.put(`/worlds/${w}/rotation/states/${s0.entity_id}/${s0.chapter_id}`, { cipher: s.cipher, nonce: s.nonce, key_version: tv })
    parts.states.done++
    emit('states', `状态 ${s0.entity_id.slice(0, 8)}`)
  }, signal)
  emit('members', '数据已全部重加密')
}

/** 给成员包裹新版本 DEK'。只处理"已经授权过旧版本"的成员（他们的安全码此前已核对过）；
 * 还在等待授权的成员不会被自动包裹，返回他们的名单，由所有者逐个核对安全码后手动授权。 */
export async function wrapNewKeyForMembers(world: World, toVersion: number, members: MemberEx[]): Promise<{ done: string[]; manual: MemberEx[]; noKeypair: MemberEx[] }> {
  const done: string[] = []
  const manual: MemberEx[] = []
  const noKeypair: MemberEx[] = []
  const pending = members.filter((m) => !m.has_new_key)
  if (!pending.length) return { done, manual, noKeypair }
  const raw = await unwrapOwn(world.id, toVersion)
  try {
    for (const m of pending) {
      if (m.key_no == null || !m.ecdh_pub) {
        noKeypair.push(m)
        continue
      }
      const trustedOld = m.has_key && m.granted_key_no === m.key_no
      if (!trustedOld) {
        manual.push(m)
        continue
      }
      await grantMember({ world, member: m, version: toVersion, dekRaw: raw })
      done.push(m.username)
    }
  } finally {
    raw.fill(0)
  }
  return { done, manual, noKeypair }
}

export async function finishRotation(world: World): Promise<void> {
  try {
    await api.post(`/worlds/${world.id}/rotation/finish`)
  } catch (e) {
    if (e instanceof ApiError) throw new RotationError(e.message, e.code)
    throw e
  }
}

export const cancelRotation = (worldId: string) => api.post(`/worlds/${worldId}/rotation/cancel`)
