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

// ---- 与 Worker 向量逐项互通（fd/A 追加）----
import { wrapMessage } from './wrap'
import { buf } from './bytes'
interface Sealed1 { plaintext: string; aad: string; nonce: string; cipher: string }
const V = existsSync(vecPath) ? JSON.parse(readFileSync(vecPath, 'utf8')) : null
const b64 = (s: string): Uint8Array<ArrayBuffer> => new Uint8Array(Buffer.from(s, 'base64'))
const sameBytes = (a: Uint8Array, b: Uint8Array) => expect(Buffer.from(a).toString('hex')).toBe(Buffer.from(b).toString('hex'))

describe.skipIf(!V)('crypto_vectors.json 全量互通', () => {
  it('Argon2id（完整参数 m=65536,t=3,p=1）得到向量里的 KEK 与恢复密钥', async () => {
    const u = V.user
    const kek = await argon2id(u.passphrase, b64(u.kdf_salt), u.kdf_params)
    sameBytes(kek, b64(u.kek))
    const rk = await argon2id(u.recovery_phrase, b64(u.recovery_salt), u.kdf_params)
    sameBytes(rk, b64(u.recovery_key))
  }, 60_000)

  it('用向量里的 KEK / 恢复密钥解私钥，私钥明文含 ecdh、sign 两份 pkcs8', async () => {
    const u = V.user
    const subtle = crypto.subtle
    for (const [keyB64, nonce, cipher, aadStr] of [
      [u.kek, u.private_nonce, u.private_cipher, u.private_aad],
      [u.recovery_key, u.recovery_nonce, u.recovery_cipher, u.recovery_aad],
    ] as const) {
      const key = await subtle.importKey('raw', b64(keyB64), 'AES-GCM', false, ['decrypt'])
      const plain = await subtle.decrypt({ name: 'AES-GCM', iv: b64(nonce), additionalData: buf(utf8(aadStr)) }, key, b64(cipher))
      const o = JSON.parse(new TextDecoder().decode(plain))
      expect(o.ecdh).toBe(u.ecdh_pkcs8)
      expect(o.sign).toBe(u.sign_pkcs8)
    }
  })

  it('unlockWithPassphrase / openWithRecovery 解出的密钥与向量公钥、安全码一致（Argon2 走 noble 后端）', async () => {
    const u = V.user
    const rec: KeypairRecord = { key_no: u.key_no, private_cipher: u.private_cipher, private_nonce: u.private_nonce, kdf_salt: u.kdf_salt, kdf_params: u.kdf_params, ecdh_pub: u.ecdh_pub, sign_pub: u.sign_pub }
    const keys = await unlockWithPassphrase(u.user_id, rec, u.passphrase)
    sameBytes(keys.ecdhPub, b64(u.ecdh_pub))
    sameBytes(keys.signPub, b64(u.sign_pub))
    expect(await fingerprintHex(keys.ecdhPub, keys.signPub)).toBe(u.fingerprint)
    const rrec: RecoveryRecord = { key_no: u.key_no, recovery_cipher: u.recovery_cipher, recovery_nonce: u.recovery_nonce, recovery_salt: u.recovery_salt, recovery_kdf: u.kdf_params }
    const plain = await openWithRecovery(u.user_id, rrec, u.recovery_phrase)
    expect(JSON.parse(new TextDecoder().decode(plain)).ecdh).toBe(u.ecdh_pkcs8)
    // 所有者安全码也能从向量公钥重算
    expect(await fingerprintHex(b64(V.owner.ecdh_pub), b64(V.owner.sign_pub))).toBe(V.owner.fingerprint)
  }, 60_000)

  async function vectorDek() {
    const u = V.user
    const rec: KeypairRecord = { key_no: u.key_no, private_cipher: u.private_cipher, private_nonce: u.private_nonce, kdf_salt: u.kdf_salt, kdf_params: u.kdf_params, ecdh_pub: u.ecdh_pub, sign_pub: u.sign_pub }
    const keys = await unlockWithPassphrase(u.user_id, rec, u.passphrase)
    const k = V.world_key
    const row: WorldKeyRow = {
      key_version: k.key_version, recipient_key_no: k.recipient_key_no, ephemeral_pub: k.ephemeral_pub, wrapped_dek: k.wrapped_dek,
      wrapped_by: k.wrapper_user_id, wrapper_key_no: 1, wrapper_fingerprint: V.owner.fingerprint, signature: k.signature_p1363,
      wrapper_sign_pub: V.owner.sign_pub, wrapper_ecdh_pub: V.owner.ecdh_pub, wrapper_name: 'owner', wrapper_is_owner: true,
    }
    const raw = await unwrapDekRaw({ row, worldId: k.world_id, userId: k.recipient_user_id, ecdhPriv: keys.ecdhPriv })
    sameBytes(raw, b64(k.dek))
    return { dek: await loadDek(raw), row, keys }
  }

  it('验签 + 解包：得到向量里的 DEK；签名消息逐字一致；改一个字节就拒绝', async () => {
    const { row } = await vectorDek()
    const k = V.world_key
    const msg = wrapMessageOf(k)
    expect(new TextDecoder().decode(msg)).toBe(k.signed_message)
    const { keys } = await vectorDek()
    await expect(unwrapDekRaw({ row: { ...row, key_version: 3 }, worldId: k.world_id, userId: k.recipient_user_id, ecdhPriv: keys.ecdhPriv })).rejects.toMatchObject({ code: 'bad_signature' })
    const bad = b64(row.signature)
    bad[10] ^= 1
    await expect(unwrapDekRaw({ row: { ...row, signature: b64e(bad) }, worldId: k.world_id, userId: k.recipient_user_id, ecdhPriv: keys.ecdhPriv })).rejects.toMatchObject({ code: 'bad_signature' })
  }, 60_000)

  it('子密钥与哈希：body_hash、段落哈希与向量一致，段落切分一致', async () => {
    const { dek } = await vectorDek()
    expect(splitParagraphs(V.hash.text)).toEqual(V.hash.paragraphs)
    expect(await bodyHash(dek, V.hash.text)).toBe(V.hash.body_hash)
    expect(await paragraphHashes(dek, V.hash.text)).toEqual(V.hash.paragraph_hashes)
  }, 60_000)

  it('正文、摘要、修订、事件摘要、状态说明、问答历史、问答块、搜索结果、建议、本地索引分片：解密得到向量明文', async () => {
    const { dek } = await vectorDek()
    const C = V.ciphertexts
    const open = async (s: Sealed1, key = dek.aes) => new TextDecoder().decode(await crypto.subtle.decrypt({ name: 'AES-GCM', iv: b64(s.nonce), additionalData: buf(utf8(s.aad)) }, key, b64(s.cipher)))
    const ids = V.ids
    const kv = V.world_key.key_version
    // 正文：用前端 aad 与 openChapterBody，同时核对 AAD 字符串与向量一致
    expect(aad.chapter(ids.chapter_id, ids.book_id, kv, ids.body_rev)).toBe(C.chapter_body.aad)
    expect(await openChapterBody(dek, b64(C.chapter_body.cipher), b64(C.chapter_body.nonce), ids.chapter_id, ids.book_id, kv, ids.body_rev)).toBe(C.chapter_body.plaintext)
    expect(aad.chapterSummary(ids.chapter_id, kv)).toBe(C.chapter_summary.aad)
    expect(await openSummary(dek, b64(C.chapter_summary.summary_cipher), ids.chapter_id, kv)).toBe(C.chapter_summary.plaintext)
    expect(aad.revision(ids.chapter_id, 4, kv)).toBe(C.chapter_revision.aad)
    expect(aad.eventSummary(ids.event_id, kv)).toBe(C.event_summary.aad)
    expect(aad.stateNote(ids.entity_id, ids.chapter_id, kv)).toBe(C.state_note.aad)
    expect(aad.conversation(ids.conversation_id, V.user.user_id, kv)).toBe(C.conversation.aad)
    expect(aad.task(9001, 0, kv)).toBe(C.task_payload.aad)
    expect(aad.task(9001, 1, kv)).toBe(C.answer_chunk_1.aad)
    expect(aad.task(9001, 2, kv)).toBe(C.answer_chunk_2.aad)
    expect(aad.task(9002, 1, kv)).toBe(C.search_result.aad)
    expect(aad.suggestion(9003, 2, 5, kv)).toBe(C.suggestion.aad)
    expect(aad.index(V.world_key.world_id, 3)).toBe(C.index_shard.aad)
    for (const name of ['chapter_revision', 'event_summary', 'state_note', 'conversation', 'task_payload', 'answer_chunk_1', 'answer_chunk_2', 'search_result', 'suggestion'] as const) {
      expect(await open(C[name]), name).toBe(C[name].plaintext)
    }
    expect(await open(C.index_shard, dek.kIndex)).toBe(C.index_shard.plaintext)
    // 回答块拼接
    expect((await open(C.answer_chunk_1)) + (await open(C.answer_chunk_2))).toBe('沈砚的师父是葛老[ent-1]。')
    // 前端加密同一明文（固定 nonce 不可控），至少能被自己解开且 AAD 绑定
    const s = await sealChapterBody(dek, C.chapter_body.plaintext, ids.chapter_id, ids.book_id, kv, ids.body_rev)
    expect(await openChapterBody(dek, s.cipher, s.nonce, ids.chapter_id, ids.book_id, kv, ids.body_rev)).toBe(C.chapter_body.plaintext)
  }, 60_000)

  it('前端 wrapDekFor 的签名消息格式与向量 signed_message 同构', async () => {
    const k = V.world_key
    const owner = await generateKeypair()
    const sig = await wrapDekFor({ dekRaw: b64(k.dek), worldId: k.world_id, userId: k.recipient_user_id, keyVersion: k.key_version, recipientKeyNo: k.recipient_key_no, recipientEcdhPub: b64(V.user.ecdh_pub), wrapperSignPriv: (await crypto.subtle.importKey('pkcs8', buf(owner.signPkcs8), { name: 'ECDSA', namedCurve: 'P-256' }, false, ['sign'])), wrapperKeyNo: 1, wrapperFingerprint: 'x' })
    const m = new TextDecoder().decode(wrapMessageOf({ ...k, ephemeral_pub: sig.ephemeral_pub, wrapped_dek: sig.wrapped_dek }))
    expect(m.split('|').slice(0, 5)).toEqual(k.signed_message.split('|').slice(0, 5))
    expect(b64(sig.wrapped_dek)).toHaveLength(40)
    expect(b64(sig.signature)).toHaveLength(64)
  })
})

function wrapMessageOf(k: { world_id: string; recipient_user_id: string; key_version: number; recipient_key_no: number; ephemeral_pub: string; wrapped_dek: string }) {
  return wrapMessage({ worldId: k.world_id, userId: k.recipient_user_id, keyVersion: k.key_version, recipientKeyNo: k.recipient_key_no, ephemeralPub: k.ephemeral_pub, wrappedDek: k.wrapped_dek })
}
