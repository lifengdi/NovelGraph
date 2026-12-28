// 用户密钥对（ECDH P-256 + ECDSA P-256）、私钥密文、恢复码（crypto.md 第 2 节）。
import { entropyToMnemonic, mnemonicToEntropy, validateMnemonic } from '@scure/bip39'
import { wordlist } from '@scure/bip39/wordlists/english.js'
import { argon2id, DEFAULT_KDF, type KdfParams } from './argon2'
import { b64d, b64e, buf, concat, fromUtf8, hex, randomBytes, utf8, type Bytes } from './bytes'
import { aesGcmDecrypt, aesGcmEncrypt, importAesGcm, sha256 } from './primitives'

const subtle = crypto.subtle

export interface UnlockedKeys {
  keyNo: number
  ecdhPriv: CryptoKey // 不可导出
  signPriv: CryptoKey // 不可导出
  ecdhPub: Bytes // 65 字节原始点
  signPub: Bytes
}

/** 服务端存的私钥密文（GET /me/keypair、/me/recovery 的字段，base64）。 */
export interface KeypairRecord {
  key_no: number
  private_cipher: string
  private_nonce: string
  kdf_salt: string
  kdf_params: KdfParams
  ecdh_pub: string
  sign_pub: string
  fingerprint?: string
}
export interface RecoveryRecord {
  key_no: number
  recovery_cipher: string
  recovery_nonce: string
  recovery_salt: string
  recovery_kdf: KdfParams
}

/** POST /me/keypair 的请求体。 */
export interface KeypairUpload {
  ecdh_pub: string
  sign_pub: string
  private_cipher: string
  private_nonce: string
  kdf_salt: string
  kdf_params: KdfParams
  recovery_cipher: string
  recovery_nonce: string
  recovery_salt: string
  recovery_kdf: KdfParams
}

export const keypairAad = (userId: string, keyNo: number) => `keypair|${userId}|${keyNo}`
export const recoveryAad = (userId: string, keyNo: number) => `recovery|${userId}|${keyNo}`

// ---- 恢复码 ----
export function newRecoveryWords(): string[] {
  return entropyToMnemonic(randomBytes(16), wordlist).split(' ')
}
export function normalizeRecovery(input: string | string[]): string {
  const ws = (Array.isArray(input) ? input : input.split(/\s+/)).map((w) => w.trim().toLowerCase()).filter(Boolean)
  return ws.join(' ')
}
export function recoveryValid(input: string | string[]): boolean {
  const s = normalizeRecovery(input)
  return s.split(' ').length === 12 && validateMnemonic(s, wordlist)
}
export const recoveryEntropy = (s: string) => mnemonicToEntropy(s, wordlist)

// ---- 密钥对 ----
export interface RawKeypair {
  ecdhPkcs8: Bytes
  signPkcs8: Bytes
  ecdhPub: Bytes
  signPub: Bytes
}

export async function generateKeypair(): Promise<RawKeypair> {
  const e = await subtle.generateKey({ name: 'ECDH', namedCurve: 'P-256' }, true, ['deriveBits'])
  const s = await subtle.generateKey({ name: 'ECDSA', namedCurve: 'P-256' }, true, ['sign', 'verify'])
  return {
    ecdhPkcs8: new Uint8Array(await subtle.exportKey('pkcs8', e.privateKey)),
    signPkcs8: new Uint8Array(await subtle.exportKey('pkcs8', s.privateKey)),
    ecdhPub: new Uint8Array(await subtle.exportKey('raw', e.publicKey)),
    signPub: new Uint8Array(await subtle.exportKey('raw', s.publicKey)),
  }
}

const privatePlain = (k: RawKeypair) => utf8(JSON.stringify({ ecdh: b64e(k.ecdhPkcs8), sign: b64e(k.signPkcs8) }))

async function sealPrivate(secret: string, plain: Bytes, aad: string, params: KdfParams = DEFAULT_KDF) {
  const salt = randomBytes(16)
  const key = await importAesGcm(await argon2id(secret, salt, params))
  const { cipher, nonce } = await aesGcmEncrypt(key, plain, aad)
  return { cipher: b64e(cipher), nonce: b64e(nonce), salt: b64e(salt), params }
}

/** 首次设置：口令 + 恢复码 各加密一份私钥。 */
export async function buildKeypairUpload(
  userId: string,
  passphrase: string,
  recoveryWords: string[],
  keys?: RawKeypair,
  keyNo = 1,
): Promise<KeypairUpload> {
  const kp = keys ?? (await generateKeypair())
  const plain = privatePlain(kp)
  const a = await sealPrivate(passphrase, plain, keypairAad(userId, keyNo))
  const r = await sealPrivate(normalizeRecovery(recoveryWords), plain, recoveryAad(userId, keyNo))
  plain.fill(0)
  return {
    ecdh_pub: b64e(kp.ecdhPub),
    sign_pub: b64e(kp.signPub),
    private_cipher: a.cipher,
    private_nonce: a.nonce,
    kdf_salt: a.salt,
    kdf_params: a.params,
    recovery_cipher: r.cipher,
    recovery_nonce: r.nonce,
    recovery_salt: r.salt,
    recovery_kdf: r.params,
  }
}

async function importPrivate(plain: Bytes, keyNo: number, ecdhPub: Bytes, signPub: Bytes): Promise<UnlockedKeys> {
  const o = JSON.parse(fromUtf8(plain)) as { ecdh: string; sign: string }
  const ecdhPriv = await subtle.importKey('pkcs8', buf(b64d(o.ecdh)), { name: 'ECDH', namedCurve: 'P-256' }, false, ['deriveBits'])
  const signPriv = await subtle.importKey('pkcs8', buf(b64d(o.sign)), { name: 'ECDSA', namedCurve: 'P-256' }, false, ['sign'])
  return { keyNo, ecdhPriv, signPriv, ecdhPub, signPub }
}

/** 用加密口令解出私钥；口令不对时抛 Error('bad_passphrase')。 */
export async function unlockWithPassphrase(userId: string, rec: KeypairRecord, passphrase: string): Promise<UnlockedKeys> {
  const key = await importAesGcm(await argon2id(passphrase, b64d(rec.kdf_salt), rec.kdf_params))
  let plain: Bytes
  try {
    plain = await aesGcmDecrypt(key, b64d(rec.private_cipher), b64d(rec.private_nonce), keypairAad(userId, rec.key_no))
  } catch {
    throw new Error('bad_passphrase')
  }
  return importPrivate(plain, rec.key_no, b64d(rec.ecdh_pub), b64d(rec.sign_pub))
}

/** 恢复码解出私钥明文（重设口令时要重新包裹，所以返回原始 JSON 明文字节）。 */
export async function openWithRecovery(userId: string, rec: RecoveryRecord, words: string | string[]): Promise<Bytes> {
  const key = await importAesGcm(await argon2id(normalizeRecovery(words), b64d(rec.recovery_salt), rec.recovery_kdf))
  try {
    return await aesGcmDecrypt(key, b64d(rec.recovery_cipher), b64d(rec.recovery_nonce), recoveryAad(userId, rec.key_no))
  } catch {
    throw new Error('bad_recovery')
  }
}

export interface RecoveryUpload {
  private_cipher: string
  private_nonce: string
  kdf_salt: string
  kdf_params: KdfParams
  recovery_cipher: string
  recovery_nonce: string
  recovery_salt: string
  recovery_kdf: KdfParams
}

/** 恢复码重设：用新口令和新恢复码重新包裹同一份私钥。 */
export async function rewrapAfterRecovery(
  userId: string,
  keyNo: number,
  plain: Bytes,
  newPassphrase: string,
  newWords: string[],
): Promise<RecoveryUpload> {
  const a = await sealPrivate(newPassphrase, plain, keypairAad(userId, keyNo))
  const r = await sealPrivate(normalizeRecovery(newWords), plain, recoveryAad(userId, keyNo))
  return {
    private_cipher: a.cipher,
    private_nonce: a.nonce,
    kdf_salt: a.salt,
    kdf_params: a.params,
    recovery_cipher: r.cipher,
    recovery_nonce: r.nonce,
    recovery_salt: r.salt,
    recovery_kdf: r.params,
  }
}

/** 恢复后同时解开私钥给当前会话用。 */
export async function keysFromPlain(plain: Bytes, rec: KeypairRecord): Promise<UnlockedKeys> {
  return importPrivate(plain, rec.key_no, b64d(rec.ecdh_pub), b64d(rec.sign_pub))
}

// ---- 安全码（N8）：客户端自己从公钥重算，不信任服务端 ----
export async function fingerprintHex(ecdhPub: Bytes, signPub: Bytes): Promise<string> {
  return hex(await sha256(ecdhPub, signPub)).slice(0, 40)
}
export const formatFingerprint = (h: string) => (h.match(/.{1,4}/g) ?? []).join(' ')
export async function safetyCode(ecdhPubB64: string, signPubB64: string): Promise<string> {
  return formatFingerprint(await fingerprintHex(b64d(ecdhPubB64), b64d(signPubB64)))
}
export { concat }
