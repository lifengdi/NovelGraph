// 世界密钥（DEK）的包裹、签名、验签、解包（crypto.md 第 3 节）。
import { b64d, b64e, buf, randomBytes, utf8, uuidBytes, type Bytes } from './bytes'

const subtle = crypto.subtle
const ECDH = { name: 'ECDH', namedCurve: 'P-256' } as const
const ECDSA = { name: 'ECDSA', namedCurve: 'P-256' } as const

export const newDekBytes = () => randomBytes(32)

export function wrapMessage(p: {
  worldId: string
  userId: string
  keyVersion: number
  recipientKeyNo: number
  ephemeralPub: string // base64
  wrappedDek: string // base64
}): Bytes {
  return utf8(`novelgraph-world-key|${p.worldId}|${p.userId}|${p.keyVersion}|${p.recipientKeyNo}|${p.ephemeralPub}|${p.wrappedDek}`)
}

async function deriveKw(privKey: CryptoKey, pubRaw: Bytes, worldId: string, keyVersion: number): Promise<CryptoKey> {
  const pub = await subtle.importKey('raw', buf(pubRaw), ECDH, false, [])
  const shared = await subtle.deriveBits({ name: 'ECDH', public: pub }, privKey, 256)
  const ikm = await subtle.importKey('raw', shared, 'HKDF', false, ['deriveKey'])
  return subtle.deriveKey(
    { name: 'HKDF', hash: 'SHA-256', salt: buf(uuidBytes(worldId)), info: buf(utf8(`novelgraph-wrap|${keyVersion}`)) },
    ikm,
    { name: 'AES-KW', length: 256 },
    false,
    ['wrapKey', 'unwrapKey'],
  )
}

export interface WrapRequest {
  user_id: string
  key_version: number
  recipient_key_no: number
  ephemeral_pub: string
  wrapped_dek: string
  wrapper_key_no: number
  wrapper_fingerprint: string
  signature: string
}

/** 给成员包裹 DEK 并签名，返回可直接 POST /worlds/{w}/keys 的请求体。dekRaw 用后由调用方清零。 */
export async function wrapDekFor(p: {
  dekRaw: Bytes
  worldId: string
  userId: string
  keyVersion: number
  recipientKeyNo: number
  recipientEcdhPub: Bytes
  wrapperSignPriv: CryptoKey
  wrapperKeyNo: number
  wrapperFingerprint: string
}): Promise<WrapRequest> {
  const eph = await subtle.generateKey(ECDH, true, ['deriveBits'])
  const ephPub = new Uint8Array(await subtle.exportKey('raw', eph.publicKey))
  const kw = await deriveKw(eph.privateKey, p.recipientEcdhPub, p.worldId, p.keyVersion)
  const tmp = await subtle.importKey('raw', buf(p.dekRaw), { name: 'AES-GCM' }, true, ['encrypt'])
  const wrapped = new Uint8Array(await subtle.wrapKey('raw', tmp, kw, 'AES-KW'))
  const ephemeral_pub = b64e(ephPub)
  const wrapped_dek = b64e(wrapped)
  const msg = wrapMessage({ worldId: p.worldId, userId: p.userId, keyVersion: p.keyVersion, recipientKeyNo: p.recipientKeyNo, ephemeralPub: ephemeral_pub, wrappedDek: wrapped_dek })
  const sig = new Uint8Array(await subtle.sign({ name: 'ECDSA', hash: 'SHA-256' }, p.wrapperSignPriv, buf(msg)))
  return {
    user_id: p.userId,
    key_version: p.keyVersion,
    recipient_key_no: p.recipientKeyNo,
    ephemeral_pub,
    wrapped_dek,
    wrapper_key_no: p.wrapperKeyNo,
    wrapper_fingerprint: p.wrapperFingerprint,
    signature: b64e(sig),
  }
}

export async function verifyWrap(p: { signPub: Bytes; message: Bytes; signature: Bytes }): Promise<boolean> {
  if (p.signature.length !== 64) return false
  const k = await subtle.importKey('raw', buf(p.signPub), ECDSA, false, ['verify'])
  return subtle.verify({ name: 'ECDSA', hash: 'SHA-256' }, k, buf(p.signature), buf(p.message))
}

/** GET /worlds/{w}/keys/me 的一行（后端对 bytea 用 base64）。 */
export interface WorldKeyRow {
  key_version: number
  recipient_key_no: number
  ephemeral_pub: string
  wrapped_dek: string
  wrapped_by: string
  wrapper_key_no: number
  wrapper_fingerprint: string
  signature: string
  wrapper_sign_pub: string
  wrapper_ecdh_pub: string
  wrapper_name: string
  wrapper_is_owner: boolean
}

export class WrapError extends Error {
  constructor(public code: 'not_owner' | 'bad_signature' | 'unwrap_failed', message: string) {
    super(message)
  }
}

/** 验签 + 解包，返回原始 DEK 字节（调用方立刻 loadDek，loadDek 会清零）。 */
export async function unwrapDekRaw(p: { row: WorldKeyRow; worldId: string; userId: string; ecdhPriv: CryptoKey }): Promise<Bytes> {
  const { row } = p
  if (!row.wrapper_is_owner) throw new WrapError('not_owner', '包裹者不是世界所有者')
  const ok = await verifyWrap({
    signPub: b64d(row.wrapper_sign_pub),
    message: wrapMessage({ worldId: p.worldId, userId: p.userId, keyVersion: row.key_version, recipientKeyNo: row.recipient_key_no, ephemeralPub: row.ephemeral_pub, wrappedDek: row.wrapped_dek }),
    signature: b64d(row.signature),
  })
  if (!ok) throw new WrapError('bad_signature', '世界密钥的签名验证失败')
  try {
    const kw = await deriveKw(p.ecdhPriv, b64d(row.ephemeral_pub), p.worldId, row.key_version)
    const key = await subtle.unwrapKey('raw', buf(b64d(row.wrapped_dek)), kw, 'AES-KW', { name: 'AES-GCM' }, true, ['encrypt'])
    return new Uint8Array(await subtle.exportKey('raw', key))
  } catch {
    throw new WrapError('unwrap_failed', '世界密钥解包失败')
  }
}
