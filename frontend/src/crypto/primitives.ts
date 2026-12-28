// AES-GCM、HKDF、AES-KW 的薄封装。密文 = ciphertext ‖ 16 字节 tag（WebCrypto 默认格式）。
import { buf, randomBytes, utf8, type Bytes } from './bytes'

const subtle = crypto.subtle

export async function importAesGcm(raw: Bytes, extractable = false): Promise<CryptoKey> {
  return subtle.importKey('raw', buf(raw), { name: 'AES-GCM' }, extractable, ['encrypt', 'decrypt'])
}

export interface Sealed {
  cipher: Bytes
  nonce: Bytes
}

export async function aesGcmEncrypt(key: CryptoKey, plain: Bytes, aad: string | Bytes, nonce: Bytes = randomBytes(12)): Promise<Sealed> {
  const ad = typeof aad === 'string' ? utf8(aad) : aad
  const ct = await subtle.encrypt({ name: 'AES-GCM', iv: buf(nonce), additionalData: buf(ad), tagLength: 128 }, key, buf(plain))
  return { cipher: new Uint8Array(ct), nonce }
}

export async function aesGcmDecrypt(key: CryptoKey, cipher: Bytes, nonce: Bytes, aad: string | Bytes): Promise<Bytes> {
  const ad = typeof aad === 'string' ? utf8(aad) : aad
  const pt = await subtle.decrypt({ name: 'AES-GCM', iv: buf(nonce), additionalData: buf(ad), tagLength: 128 }, key, buf(cipher))
  return new Uint8Array(pt)
}

/** HKDF-SHA256，输出 32 字节。salt 缺省为空（0 字节）。 */
export async function hkdfBits(ikm: Bytes, info: string, salt: Bytes = new Uint8Array(0)): Promise<Bytes> {
  const k = await subtle.importKey('raw', buf(ikm), 'HKDF', false, ['deriveBits'])
  const bits = await subtle.deriveBits({ name: 'HKDF', hash: 'SHA-256', salt: buf(salt), info: buf(utf8(info)) }, k, 256)
  return new Uint8Array(bits)
}

export async function sha256(...parts: Bytes[]): Promise<Bytes> {
  const total = parts.reduce((n, p) => n + p.length, 0)
  const all = new Uint8Array(total)
  let o = 0
  for (const p of parts) {
    all.set(p, o)
    o += p.length
  }
  return new Uint8Array(await subtle.digest('SHA-256', buf(all)))
}
