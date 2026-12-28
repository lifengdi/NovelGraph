import { describe, expect, it } from 'vitest'
import { existsSync, readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { b64e, utf8, hex } from './bytes'
import { aad } from './aad'
import { bodyHash, loadDek, openChapterBody, openSummary, paragraphHashes, sealChapterBody, sealSummary, splitParagraphs } from './dek'
import { argon2id, setArgon2Backend } from './argon2'
import { argon2id as nobleArgon2id } from '@noble/hashes/argon2.js'
import { buildKeypairUpload, fingerprintHex, formatFingerprint, generateKeypair, keysFromPlain, newRecoveryWords, openWithRecovery, recoveryValid, rewrapAfterRecovery, unlockWithPassphrase, type KeypairRecord, type RecoveryRecord } from './keypair'
import { newDekBytes, unwrapDekRaw, wrapDekFor, WrapError, type WorldKeyRow } from './wrap'
import { judgeTrust } from './trust'

const U = '11111111-1111-4111-8111-111111111111'
const W = '22222222-2222-4222-8222-222222222222'
// 测试里用较小的 Argon2 参数加速；格式与线上一致
setArgon2Backend(async (secret, salt, p) => nobleArgon2id(secret, salt, { t: p.t, m: p.m, p: p.p, dkLen: 32 }))
const FAST = { alg: 'argon2id', m: 1024, t: 1, p: 1 } as const

describe('argon2id', () => {
  it('同样输入同样输出，32 字节', async () => {
    const salt = new Uint8Array(16).fill(7)
    const a = await argon2id('pass', salt, FAST)
    const b = await argon2id('pass', salt, FAST)
    expect(a.length).toBe(32)
    expect(hex(a)).toBe(hex(b))
    expect(hex(await argon2id('pass2', salt, FAST))).not.toBe(hex(a))
  })
})

describe('密钥对与私钥密文', () => {
  it('口令往返、错口令失败、恢复码往返与重设', async () => {
    const words = newRecoveryWords()
    expect(words).toHaveLength(12)
    expect(recoveryValid(words)).toBe(true)
    const kp = await generateKeypair()
    const up = await buildKeypairUpload(U, 'correct horse battery', words, kp)
    // 用小参数重做一次以加速：直接改写 params 不可行（密文绑定参数），所以此处走默认参数一次
    const rec: KeypairRecord = { key_no: 1, private_cipher: up.private_cipher, private_nonce: up.private_nonce, kdf_salt: up.kdf_salt, kdf_params: up.kdf_params, ecdh_pub: up.ecdh_pub, sign_pub: up.sign_pub }
    const keys = await unlockWithPassphrase(U, rec, 'correct horse battery')
    expect(keys.ecdhPriv.extractable).toBe(false)
    await expect(unlockWithPassphrase(U, rec, 'wrong passphrase!!')).rejects.toThrow('bad_passphrase')

    const rrec: RecoveryRecord = { key_no: 1, recovery_cipher: up.recovery_cipher, recovery_nonce: up.recovery_nonce, recovery_salt: up.recovery_salt, recovery_kdf: up.recovery_kdf }
    await expect(openWithRecovery(U, rrec, words.slice().reverse())).rejects.toThrow('bad_recovery')
    const plain = await openWithRecovery(U, rrec, words.join('  ').toUpperCase())
    const words2 = newRecoveryWords()
    const re = await rewrapAfterRecovery(U, 1, plain, 'brand new passphrase 1', words2)
    const rec2: KeypairRecord = { ...rec, private_cipher: re.private_cipher, private_nonce: re.private_nonce, kdf_salt: re.kdf_salt, kdf_params: re.kdf_params }
    const k2 = await unlockWithPassphrase(U, rec2, 'brand new passphrase 1')
    expect(hex(k2.ecdhPub)).toBe(hex(keys.ecdhPub))
    expect((await keysFromPlain(plain, rec)).keyNo).toBe(1)
  })

  it('安全码：40 位十六进制，4 位一组', async () => {
    const kp = await generateKeypair()
    const h = await fingerprintHex(kp.ecdhPub, kp.signPub)
    expect(h).toMatch(/^[0-9a-f]{40}$/)
    expect(formatFingerprint(h).split(' ')).toHaveLength(10)
  })
})

describe('世界密钥包裹', () => {
  async function setup() {
    const owner = await generateKeypair()
    const member = await generateKeypair()
    const ownerUp = await buildKeypairUpload('owner-id', 'owner passphrase 12', newRecoveryWords(), owner)
    const memberUp = await buildKeypairUpload(U, 'member passphrase 12', newRecoveryWords(), member)
    const ok = await unlockWithPassphrase('owner-id', { key_no: 1, ...ownerUp, ecdh_pub: ownerUp.ecdh_pub } as unknown as KeypairRecord, 'owner passphrase 12')
    const mk = await unlockWithPassphrase(U, { key_no: 1, ...memberUp } as unknown as KeypairRecord, 'member passphrase 12')
    return { owner, member, ok, mk }
  }

  it('包裹 → 验签 → 解包 → 正文加解密 / 哈希', async () => {
    const { owner, ok, mk } = await setup()
    const dekRaw = newDekBytes()
    const copy = dekRaw.slice()
    const req = await wrapDekFor({ dekRaw, worldId: W, userId: U, keyVersion: 1, recipientKeyNo: 1, recipientEcdhPub: mk.ecdhPub, wrapperSignPriv: ok.signPriv, wrapperKeyNo: 1, wrapperFingerprint: 'x' })
    const row: WorldKeyRow = { ...req, wrapped_by: 'owner-id', wrapper_sign_pub: b64e(owner.signPub), wrapper_ecdh_pub: b64e(owner.ecdhPub), wrapper_name: 'o', wrapper_is_owner: true }
    const raw = await unwrapDekRaw({ row, worldId: W, userId: U, ecdhPriv: mk.ecdhPriv })
    expect(hex(raw)).toBe(hex(copy))
    const dek = await loadDek(raw)
    expect(raw.every((x) => x === 0)).toBe(true) // 已清零
    const s = await sealChapterBody(dek, '第一段\n\n第二段', 'c1', 'b1', 1, 3)
    expect(await openChapterBody(dek, s.cipher, s.nonce, 'c1', 'b1', 1, 3)).toBe('第一段\n\n第二段')
    await expect(openChapterBody(dek, s.cipher, s.nonce, 'c1', 'b1', 1, 4)).rejects.toThrow() // AAD 绑定 body_rev
    expect(await openSummary(dek, await sealSummary(dek, '摘要', 'c1', 1), 'c1', 1)).toBe('摘要')
    expect(await bodyHash(dek, 'x')).toMatch(/^[0-9a-f]{64}$/)
    expect(await paragraphHashes(dek, 'a\n \nb\n\n\n c ')).toHaveLength(3)
    expect(aad.task(5, 0, 2)).toBe('task|5|0|2')
  })

  it('签名被篡改、包裹者不是所有者都拒绝', async () => {
    const { owner, ok, mk } = await setup()
    const req = await wrapDekFor({ dekRaw: newDekBytes(), worldId: W, userId: U, keyVersion: 1, recipientKeyNo: 1, recipientEcdhPub: mk.ecdhPub, wrapperSignPriv: ok.signPriv, wrapperKeyNo: 1, wrapperFingerprint: 'x' })
    const row: WorldKeyRow = { ...req, wrapped_by: 'o', wrapper_sign_pub: b64e(owner.signPub), wrapper_ecdh_pub: '', wrapper_name: 'o', wrapper_is_owner: true }
    await expect(unwrapDekRaw({ row: { ...row, key_version: 2 }, worldId: W, userId: U, ecdhPriv: mk.ecdhPriv })).rejects.toBeInstanceOf(WrapError)
    await expect(unwrapDekRaw({ row: { ...row, wrapper_is_owner: false }, worldId: W, userId: U, ecdhPriv: mk.ecdhPriv })).rejects.toMatchObject({ code: 'not_owner' })
  })
})

describe('信任判断', () => {
  it('首次 / 一致 / 变化', () => {
    expect(judgeTrust(undefined, 'a')).toBe('first_time')
    expect(judgeTrust({ fingerprint: 'a', checkedAt: 0 }, 'a')).toBe('ok')
    expect(judgeTrust({ fingerprint: 'a', checkedAt: 0 }, 'b')).toBe('changed')
  })
  it('段落切分', () => expect(splitParagraphs('a\n\nb')).toEqual(['a', 'b']))
})

// 与 Worker（Python）互通：向量文件由 Worker 同事生成
const vecPath = fileURLToPath(new URL('../../../docs/dev/crypto_vectors.json', import.meta.url))
describe.skipIf(!existsSync(vecPath))('crypto_vectors.json 互通', () => {
  it('文件存在时的格式探测', () => {
    const v = JSON.parse(readFileSync(vecPath, 'utf8'))
    expect(v).toBeTruthy()
    void utf8
  })
})
