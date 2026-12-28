// DEK 的内存形态（R15）：原始字节只在导入时短暂存在，之后全是不可导出的 CryptoKey。
import { buf, concat, hex, utf8, type Bytes } from './bytes'
import { aad } from './aad'
import { aesGcmDecrypt, aesGcmEncrypt, importAesGcm, type Sealed } from './primitives'

const subtle = crypto.subtle

export interface Dek {
  /** 加解密正文、摘要等（AES-256-GCM）。 */
  aes: CryptoKey
  /** HKDF 基密钥，用于派生子密钥。 */
  base: CryptoKey
  /** HMAC-SHA256：body_hash、段落哈希。 */
  kHash: CryptoKey
  /** AES-GCM：浏览器本地索引分片。 */
  kIndex: CryptoKey
}

/** 导入原始 32 字节，导入后清零传入的数组。 */
export async function loadDek(raw: Bytes): Promise<Dek> {
  if (raw.length !== 32) throw new Error('DEK must be 32 bytes')
  const aes = await importAesGcm(raw, false)
  const base = await subtle.importKey('raw', buf(raw), 'HKDF', false, ['deriveKey', 'deriveBits'])
  raw.fill(0)
  const empty = new Uint8Array(0)
  const kHash = await subtle.deriveKey(
    { name: 'HKDF', hash: 'SHA-256', salt: buf(empty), info: buf(utf8('body-hash')) },
    base,
    { name: 'HMAC', hash: 'SHA-256', length: 256 },
    false,
    ['sign'],
  )
  const kIndex = await subtle.deriveKey(
    { name: 'HKDF', hash: 'SHA-256', salt: buf(empty), info: buf(utf8('local-index')) },
    base,
    { name: 'AES-GCM', length: 256 },
    false,
    ['encrypt', 'decrypt'],
  )
  return { aes, base, kHash, kIndex }
}

async function hmacHex(dek: Dek, text: string): Promise<string> {
  return hex(await subtle.sign('HMAC', dek.kHash, buf(utf8(text))))
}

/** body_hash = hex(HMAC(K_hash, UTF-8 正文))。 */
export const bodyHash = (dek: Dek, body: string) => hmacHex(dek, body)

/** 段落 = 按 \n\s*\n 切分、去首尾空白后的非空块，序号从 0 开始。 */
export function splitParagraphs(body: string): string[] {
  return body
    .split(/\n\s*\n/)
    .map((p) => p.trim())
    .filter((p) => p.length > 0)
}
export async function paragraphHashes(dek: Dek, body: string): Promise<string[]> {
  return Promise.all(splitParagraphs(body).map((p) => hmacHex(dek, p)))
}

// ---- 通用加解密（调用方给 AAD） ----
export const sealText = (dek: Dek, text: string, aadStr: string): Promise<Sealed> => aesGcmEncrypt(dek.aes, utf8(text), aadStr)
export async function openText(dek: Dek, cipher: Bytes, nonce: Bytes, aadStr: string): Promise<string> {
  return new TextDecoder().decode(await aesGcmDecrypt(dek.aes, cipher, nonce, aadStr))
}

/** summary_cipher = nonce ‖ ct（表里没有 nonce 列）。 */
export async function sealSummary(dek: Dek, text: string, chapterId: string, keyVersion: number): Promise<Bytes> {
  const s = await sealText(dek, text, aad.chapterSummary(chapterId, keyVersion))
  return concat(s.nonce, s.cipher)
}
export async function openSummary(dek: Dek, blob: Bytes, chapterId: string, keyVersion: number): Promise<string> {
  return openText(dek, blob.subarray(12), blob.subarray(0, 12), aad.chapterSummary(chapterId, keyVersion))
}

export async function sealChapterBody(dek: Dek, body: string, chapterId: string, bookId: string, keyVersion: number, bodyRev: number) {
  return sealText(dek, body, aad.chapter(chapterId, bookId, keyVersion, bodyRev))
}
export async function openChapterBody(dek: Dek, cipher: Bytes, nonce: Bytes, chapterId: string, bookId: string, keyVersion: number, bodyRev: number) {
  return openText(dek, cipher, nonce, aad.chapter(chapterId, bookId, keyVersion, bodyRev))
}
