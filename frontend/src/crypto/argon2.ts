// Argon2id（WASM，argon2-browser 的内嵌版，不需要单独的 .wasm 文件，CSP 只要 'wasm-unsafe-eval'）。
import { utf8, type Bytes } from './bytes'

export interface KdfParams {
  alg: 'argon2id'
  m: number
  t: number
  p: number
}
export const DEFAULT_KDF: KdfParams = { alg: 'argon2id', m: 65536, t: 3, p: 1 }

interface Argon2Lib {
  ArgonType: { Argon2id: number }
  hash(o: Record<string, unknown>): Promise<{ hash: Uint8Array }>
}
export type Argon2Fn = (secret: Bytes, salt: Bytes, p: KdfParams) => Promise<Bytes>

// 测试环境（Node）里 argon2-browser 的 WASM 加载器不可用，单测用 setArgon2Backend 换成 @noble/hashes。
let backend: Argon2Fn | null = null
export const setArgon2Backend = (f: Argon2Fn | null) => {
  backend = f
}

async function wasmArgon2(secret: Bytes, salt: Bytes, params: KdfParams): Promise<Bytes> {
  // 懒加载：只有真正派生密钥时才加载 WASM
  // @ts-expect-error 没有类型声明
  const mod = (await import('argon2-browser/dist/argon2-bundled.min.js')) as { default?: Argon2Lib }
  const lib = (mod.default ?? mod) as Argon2Lib
  const r = await lib.hash({ pass: secret, salt, time: params.t, mem: params.m, parallelism: params.p, hashLen: 32, type: lib.ArgonType.Argon2id })
  return new Uint8Array(r.hash)
}

/** 口令（或 12 词恢复码）→ 32 字节。输入按 UTF-8 原样处理，不做 Unicode 规范化（与 Worker 一致）。 */
export async function argon2id(secret: string, salt: Bytes, params: KdfParams = DEFAULT_KDF): Promise<Bytes> {
  if (params.alg !== 'argon2id') throw new Error('unsupported kdf: ' + params.alg)
  return (backend ?? wasmArgon2)(utf8(secret), salt, params)
}
