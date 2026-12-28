// @vitest-environment jsdom
import { describe, expect, it } from 'vitest'
import { b64ToHex, changedParas, countWords, diffParagraphs, hexToB64, mentionedIds, renderMd } from './logic'
import { aad, bodyHash, loadDek, openText, paragraphHashes, sealChapterBody, sealText, openChapterBody } from '@/crypto'

describe('changedParas', () => {
  it('没变化 → 空', () => expect(changedParas(['a', 'b'], ['a', 'b'])).toEqual([]))
  it('改中间一段', () => expect(changedParas(['a', 'b', 'c'], ['a', 'X', 'c'])).toEqual([1]))
  it('末尾追加两段', () => expect(changedParas(['a'], ['a', 'b', 'c'])).toEqual([1, 2]))
  it('开头插入一段（后面的段落内容没变，不算改动）', () => expect(changedParas(['a', 'b'], ['N', 'a', 'b'])).toEqual([0]))
  it('删除一段不产生序号', () => expect(changedParas(['a', 'b', 'c'], ['a', 'c'])).toEqual([]))
  it('全空 → 全新', () => expect(changedParas([], ['x', 'y'])).toEqual([0, 1]))
})
describe('hex/base64', () => {
  it('往返', () => expect(b64ToHex(hexToB64('00ff10ab'))).toBe('00ff10ab'))
})
describe('diffParagraphs', () => {
  it('相同/修改/新增', () => {
    const d = diffParagraphs('甲\n\n乙\n\n丙', '甲\n\n乙改\n\n丙\n\n丁')
    expect(d.map((r) => r.kind)).toEqual(['same', 'mod', 'same', 'add'])
    expect(d[1]).toMatchObject({ left: '乙', right: '乙改' })
  })
})
describe('其它', () => {
  it('字数去空白', () => expect(countWords('你 好\n\nab')).toBe(4))
  it('renderMd 去掉脚本', () => {
    const h = renderMd('正文<script>alert(1)</script><img src=x onerror=alert(1)>')
    expect(h).not.toContain('<script')
    expect(h).not.toContain('onerror')
  })
  it('mentionedIds 取最长名字', () => expect(mentionedIds('@沈砚青 来了，@沈砚 也来了', new Map([['沈砚', 'a'], ['沈砚青', 'b']])).sort()).toEqual(['a', 'b']))
})
describe('章节密文与修订 AAD', () => {
  it('正文 AAD 含 body_rev；修订 AAD 含修订版本号', async () => {
    const dek = await loadDek(new Uint8Array(32).fill(5))
    const s = await sealChapterBody(dek, '正文', 'c1', 'b1', 1, 3)
    expect(await openChapterBody(dek, s.cipher, s.nonce, 'c1', 'b1', 1, 3)).toBe('正文')
    await expect(openChapterBody(dek, s.cipher, s.nonce, 'c1', 'b1', 1, 4)).rejects.toThrow()
    const r = await sealText(dek, '正文', aad.revision('c1', 7, 1))
    expect(await openText(dek, r.cipher, r.nonce, aad.revision('c1', 7, 1))).toBe('正文')
    await expect(openText(dek, r.cipher, r.nonce, aad.revision('c1', 8, 1))).rejects.toThrow()
    const hs = await paragraphHashes(dek, '甲\n\n乙')
    expect(hs).toHaveLength(2)
    expect(hs[0]).toBe(await bodyHash(dek, '甲'))
  })
})
