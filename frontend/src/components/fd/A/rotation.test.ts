import { describe, expect, it } from 'vitest'
import { aad, b64e, loadDek, newDekBytes, openChapterBody, openSummary, openText, sealChapterBody, sealSummary, sealText } from '@/crypto'
import { b64d } from '@/crypto'
import { reencryptEventSummary, reencryptRevision, reencryptStateNote, reencryptSummary, todoCount } from './rotation'
import { memberKeyState, type MemberEx } from './keys'

const C = '55555555-5555-4555-8555-555555555555'
const B = '44444444-4444-4444-8444-444444444444'
const E = '77777777-7777-4777-8777-777777777777'
const S = '66666666-6666-4666-8666-666666666666'

async function two() {
  return { o: await loadDek(newDekBytes()), n: await loadDek(newDekBytes()) }
}

describe('轮换：各类密文用新密钥与新 AAD 重加密', () => {
  it('事件摘要、状态说明', async () => {
    const { o, n } = await two()
    const e = await sealText(o, '事件摘要', aad.eventSummary(E, 1))
    const re = await reencryptEventSummary(o, n, E, 1, 2, b64e(e.cipher), b64e(e.nonce))
    expect(await openText(n, b64d(re.cipher), b64d(re.nonce), aad.eventSummary(E, 2))).toBe('事件摘要')
    await expect(openText(o, b64d(re.cipher), b64d(re.nonce), aad.eventSummary(E, 1))).rejects.toThrow() // 旧密钥解不开
    const s = await sealText(o, '突破', aad.stateNote(S, C, 1))
    const rs = await reencryptStateNote(o, n, S, C, 1, 2, b64e(s.cipher), b64e(s.nonce))
    expect(await openText(n, b64d(rs.cipher), b64d(rs.nonce), aad.stateNote(S, C, 2))).toBe('突破')
  })

  it('章节摘要（nonce ‖ 密文）', async () => {
    const { o, n } = await two()
    const blob = b64e(await sealSummary(o, '摘要', C, 1))
    expect(await openSummary(n, b64d(await reencryptSummary(o, n, C, 1, 2, blob)), C, 2)).toBe('摘要')
  })

  it('修订：按修订 AAD 解；退回按正文 AAD 逐个 body_rev 试；解不开就报错', async () => {
    const { o, n } = await two()
    const ch = { id: C, book_id: B, body_rev: 5 }
    const a = await sealText(o, '第一版', aad.revision(C, 3, 1))
    const ra = await reencryptRevision(o, n, ch, 3, 1, 2, b64e(a.cipher), b64e(a.nonce))
    expect(await openText(n, b64d(ra.cipher), b64d(ra.nonce), aad.revision(C, 3, 2))).toBe('第一版')
    // 服务端没收到修订密文时存的是正文密文（正文 AAD，body_rev=4）
    const b = await sealChapterBody(o, '正文', C, B, 1, 4)
    const rb = await reencryptRevision(o, n, ch, 7, 1, 2, b64e(b.cipher), b64e(b.nonce))
    expect(await openText(n, b64d(rb.cipher), b64d(rb.nonce), aad.revision(C, 7, 2))).toBe('正文')
    const bad = await sealText(o, 'x', 'other|aad')
    await expect(reencryptRevision(o, n, ch, 1, 1, 2, b64e(bad.cipher), b64e(bad.nonce))).rejects.toMatchObject({ code: 'revision_undecryptable' })
    void openChapterBody
  })

  it('todoCount 把四类相加', () => {
    expect(todoCount({ to_version: 2, chapters: [{ id: 'a', book_id: 'b', version: 1, body_rev: 1, key_version: 1 }], events: [{ id: 'e', version: 1 }, { id: 'f', version: 1 }] })).toBe(3)
  })
})

describe('成员授权状态', () => {
  const m = (o: Partial<MemberEx>): MemberEx => ({ user_id: 'u', username: 'u', role: 'editor', key_no: 1, fingerprint: 'f', ecdh_pub: 'a', sign_pub: 'b', has_key: false, granted_key_no: null, has_new_key: false, ...o })
  it('等待授权 / 已授权 / 换了密钥对 / 没有密钥对 / 未加密', () => {
    expect(memberKeyState(m({}), true)).toBe('waiting')
    expect(memberKeyState(m({ has_key: true, granted_key_no: 1 }), true)).toBe('granted')
    expect(memberKeyState(m({ has_key: true, granted_key_no: 1, key_no: 2 }), true)).toBe('key_changed')
    expect(memberKeyState(m({ key_no: null, ecdh_pub: null, sign_pub: null }), true)).toBe('no_keypair')
    expect(memberKeyState(m({ role: 'owner', has_key: true, granted_key_no: 1 }), true)).toBe('owner')
    expect(memberKeyState(m({}), false)).toBe('plain')
  })
})
