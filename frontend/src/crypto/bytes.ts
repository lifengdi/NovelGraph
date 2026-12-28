// 字节与 base64 / UTF-8 / UUID 小工具。base64 一律标准格式（带 =）。
export type Bytes = Uint8Array

const enc = new TextEncoder()
const dec = new TextDecoder()

export const utf8 = (s: string): Bytes => enc.encode(s)
export const fromUtf8 = (b: Bytes | ArrayBuffer): string => dec.decode(b)

/** WebCrypto 的参数类型在新版 TS 里要求 ArrayBuffer 支撑的视图，这里统一转一次。 */
export const buf = (b: Bytes | ArrayBuffer): BufferSource => b as unknown as BufferSource

export function b64e(b: Bytes | ArrayBuffer): string {
  const u = b instanceof Uint8Array ? b : new Uint8Array(b)
  let s = ''
  for (let i = 0; i < u.length; i += 0x8000) s += String.fromCharCode(...u.subarray(i, i + 0x8000))
  return btoa(s)
}

export function b64d(s: string): Bytes {
  const bin = atob(s)
  const out = new Uint8Array(bin.length)
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i)
  return out
}

export function hex(b: Bytes | ArrayBuffer): string {
  const u = b instanceof Uint8Array ? b : new Uint8Array(b)
  return Array.from(u, (x) => x.toString(16).padStart(2, '0')).join('')
}

export function concat(...parts: Bytes[]): Bytes {
  const out = new Uint8Array(parts.reduce((n, p) => n + p.length, 0))
  let o = 0
  for (const p of parts) {
    out.set(p, o)
    o += p.length
  }
  return out
}

export function randomBytes(n: number): Bytes {
  return crypto.getRandomValues(new Uint8Array(n))
}

/** UUID（带连字符）→ 16 字节。 */
export function uuidBytes(id: string): Bytes {
  const h = id.replace(/-/g, '')
  if (!/^[0-9a-fA-F]{32}$/.test(h)) throw new Error('bad uuid: ' + id)
  const out = new Uint8Array(16)
  for (let i = 0; i < 16; i++) out[i] = parseInt(h.slice(i * 2, i * 2 + 2), 16)
  return out
}
