// 个人加密设置用的密钥小工具：用口令解出私钥明文，再重新包裹（口令不变更换恢复码、口令更换）。
// 私钥明文只在函数内存活，用完清零。AAD 与 crypto/keypair.ts 完全一致。
import {
  aesGcmDecrypt, aesGcmEncrypt, argon2id, b64d, b64e, DEFAULT_KDF, importAesGcm, keypairAad, normalizeRecovery, randomBytes, recoveryAad,
  type Bytes, type KdfParams, type KeypairRecord, type RecoveryUpload,
} from '@/crypto'

async function seal(secret: string, plain: Bytes, aad: string, params: KdfParams = DEFAULT_KDF) {
  const salt = randomBytes(16)
  const key = await importAesGcm(await argon2id(secret, salt, params))
  const { cipher, nonce } = await aesGcmEncrypt(key, plain, aad)
  return { cipher: b64e(cipher), nonce: b64e(nonce), salt: b64e(salt), params }
}

/** 用加密口令解出私钥明文字节；口令不对抛 Error('bad_passphrase')。 */
export async function openPrivate(userId: string, rec: KeypairRecord, passphrase: string): Promise<Bytes> {
  const key = await importAesGcm(await argon2id(passphrase, b64d(rec.kdf_salt), rec.kdf_params))
  try {
    return await aesGcmDecrypt(key, b64d(rec.private_cipher), b64d(rec.private_nonce), keypairAad(userId, rec.key_no))
  } catch {
    throw new Error('bad_passphrase')
  }
}

export interface PassphraseUpload {
  private_cipher: string
  private_nonce: string
  kdf_salt: string
  kdf_params: KdfParams
}

/** PUT /me/keypair 的请求体（不含再验证字段）：同一份私钥换新口令包裹。 */
export async function rewrapWithPassphrase(userId: string, rec: KeypairRecord, oldPass: string, newPass: string): Promise<PassphraseUpload> {
  const plain = await openPrivate(userId, rec, oldPass)
  try {
    const a = await seal(newPass, plain, keypairAad(userId, rec.key_no))
    return { private_cipher: a.cipher, private_nonce: a.nonce, kdf_salt: a.salt, kdf_params: a.params }
  } finally {
    plain.fill(0)
  }
}

/** POST /me/recovery 的请求体（不含再验证字段）：口令保持不变，用新恢复码重新包裹，旧恢复码作废。 */
export async function rewrapWithNewRecovery(userId: string, rec: KeypairRecord, passphrase: string, words: string[]): Promise<RecoveryUpload> {
  const plain = await openPrivate(userId, rec, passphrase)
  try {
    const a = await seal(passphrase, plain, keypairAad(userId, rec.key_no))
    const r = await seal(normalizeRecovery(words), plain, recoveryAad(userId, rec.key_no))
    return {
      private_cipher: a.cipher, private_nonce: a.nonce, kdf_salt: a.salt, kdf_params: a.params,
      recovery_cipher: r.cipher, recovery_nonce: r.nonce, recovery_salt: r.salt, recovery_kdf: r.params,
    }
  } finally {
    plain.fill(0)
  }
}
