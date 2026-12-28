// 成员授权用的密钥小工具：核对安全码、取回自己的 DEK 原始字节、包裹给成员并签名。
// 绝不自动包裹：所有调用都来自所有者在界面上的明确点击（R2）。
import { api } from '@/api/client'
import type { Member, World } from '@/api/types'
import { b64d, fingerprintHex, formatFingerprint, getTrusted, setTrusted, unwrapDekRaw, wrapDekFor, type Bytes, type WorldKeyRow } from '@/crypto'
import { useKeyringStore } from '@/stores/keyring'
import { useSessionStore } from '@/stores/session'

/** /members 的一行（后端新增了 granted_key_no、has_new_key）。 */
export interface MemberEx extends Member {
  granted_key_no: number | null
  has_new_key: boolean
}

export type MemberKeyState =
  | 'plain' // 世界没开正文加密，不需要授权
  | 'owner' // 所有者自己
  | 'granted' // 已授权，且用的是对方现在的密钥对
  | 'waiting' // 等待授权（有密钥对，还没有世界密钥）
  | 'no_keypair' // 对方还没设置加密口令，无法授权
  | 'key_changed' // 对方换了密钥对：旧授权作废，必须重新核对

export function memberKeyState(m: MemberEx, encrypted: boolean): MemberKeyState {
  if (!encrypted) return 'plain'
  if (m.role === 'owner' && m.has_key) return 'owner'
  if (m.key_no == null || !m.ecdh_pub || !m.sign_pub) return 'no_keypair'
  if (m.has_key && m.granted_key_no != null && m.granted_key_no !== m.key_no) return 'key_changed'
  return m.has_key ? 'granted' : 'waiting'
}

/** 客户端从公钥重算安全码（N8），不信任服务端给的 fingerprint。后端的 base64 可能带换行，先去掉空白。 */
export const clean64 = (s: string) => s.replace(/\s+/g, '')
export async function memberFingerprint(m: Pick<Member, 'ecdh_pub' | 'sign_pub'>): Promise<string | null> {
  if (!m.ecdh_pub || !m.sign_pub) return null
  return fingerprintHex(b64d(clean64(m.ecdh_pub)), b64d(clean64(m.sign_pub)))
}
export const showCode = formatFingerprint

// 本机记住"我核对过的某成员的安全码"：用 trust 表，键里把成员 id 编进 userId 位置。
const memberTrustKey = (memberId: string) => `member:${memberId}`
export const getMemberTrusted = (memberId: string, worldId: string) => getTrusted(memberTrustKey(memberId), worldId)
export const setMemberTrusted = (memberId: string, worldId: string, fp: string) => setTrusted(memberTrustKey(memberId), worldId, fp)

export function requireKeys() {
  const ring = useKeyringStore()
  const keys = ring.getKeys()
  const me = useSessionStore().user
  if (!keys || !me || !ring.fingerprint) throw new Error('请先解锁加密口令')
  return { ring, keys, me, fingerprint: ring.fingerprint }
}

/** 从服务端取回自己某个版本的 world_key，验签解包得到原始 DEK 字节（调用方用完要清零）。 */
export async function unwrapOwn(worldId: string, version: number): Promise<Bytes> {
  const { keys, me } = requireKeys()
  const rows = await api.get<WorldKeyRow[]>(`/worlds/${worldId}/keys/me`)
  const row = rows.find((r) => r.key_version === version)
  if (!row) throw new Error(`找不到第 ${version} 版世界密钥`)
  return unwrapDekRaw({ row, worldId, userId: me.id, ecdhPriv: keys.ecdhPriv })
}

/** 用成员当前公钥包裹 DEK、签名并上传。成员换过密钥对时，先作废他的旧包裹。 */
export async function grantMember(p: { world: Pick<World, 'id'>; member: MemberEx; version: number; dekRaw: Bytes; replaceOld?: boolean }): Promise<void> {
  const { keys, fingerprint } = requireKeys()
  const m = p.member
  if (m.key_no == null || !m.ecdh_pub) throw new Error(`${m.username} 还没有设置加密口令`)
  const req = await wrapDekFor({
    dekRaw: p.dekRaw.slice(),
    worldId: p.world.id,
    userId: m.user_id,
    keyVersion: p.version,
    recipientKeyNo: m.key_no,
    recipientEcdhPub: b64d(clean64(m.ecdh_pub)),
    wrapperSignPriv: keys.signPriv,
    wrapperKeyNo: keys.keyNo,
    wrapperFingerprint: fingerprint,
  })
  if (p.replaceOld) await api.del(`/worlds/${p.world.id}/keys/${m.user_id}`)
  await api.post(`/worlds/${p.world.id}/keys`, req)
}

/** 给自己包裹（创建新版本密钥时暂存 DEK'，断点续做靠它取回）。 */
export async function grantSelf(worldId: string, version: number, dekRaw: Bytes): Promise<void> {
  const { keys, me, fingerprint } = requireKeys()
  const req = await wrapDekFor({
    dekRaw: dekRaw.slice(),
    worldId,
    userId: me.id,
    keyVersion: version,
    recipientKeyNo: keys.keyNo,
    recipientEcdhPub: keys.ecdhPub,
    wrapperSignPriv: keys.signPriv,
    wrapperKeyNo: keys.keyNo,
    wrapperFingerprint: fingerprint,
  })
  await api.post(`/worlds/${worldId}/keys`, req)
}
