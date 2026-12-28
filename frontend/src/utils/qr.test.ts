import { describe, expect, it } from 'vitest'
import { qrMatrix, qrSvg } from './qr'

const MASKS = [
  (r: number, c: number) => (r + c) % 2 === 0,
  (r: number) => r % 2 === 0,
  (_r: number, c: number) => c % 3 === 0,
  (r: number, c: number) => (r + c) % 3 === 0,
  (r: number, c: number) => (Math.floor(r / 2) + Math.floor(c / 3)) % 2 === 0,
  (r: number, c: number) => ((r * c) % 2) + ((r * c) % 3) === 0,
  (r: number, c: number) => (((r * c) % 2) + ((r * c) % 3)) % 2 === 0,
  (r: number, c: number) => (((r + c) % 2) + ((r * c) % 3)) % 2 === 0,
]

/** 只对版本 1 的矩阵：读格式信息 → 去掩码 → 按之字形取出码字。 */
function readV1(m: boolean[][]): { mask: number; bytes: number[] } {
  const n = m.length
  let fmt = 0
  for (let i = 0; i <= 5; i++) fmt |= (m[i][8] ? 1 : 0) << i
  fmt |= (m[7][8] ? 1 : 0) << 6
  fmt |= (m[8][8] ? 1 : 0) << 7
  fmt |= (m[8][7] ? 1 : 0) << 8
  for (let i = 9; i < 15; i++) fmt |= (m[8][14 - i] ? 1 : 0) << i
  const data = (fmt ^ 0x5412) >>> 10
  const mask = data & 7
  expect(data >>> 3).toBe(0) // 纠错等级 M
  const bits: number[] = []
  let up = true
  for (let right = n - 1; right >= 1; right -= 2) {
    for (let k = 0; k < n; k++) {
      const r = up ? n - 1 - k : k
      for (let j = 0; j < 2; j++) {
        const c = right - j
        const fnArea = (r < 9 && (c < 9 || c >= n - 8)) || (r >= n - 8 && c < 9) || r === 6 || c === 6
        if (!fnArea) bits.push(m[r][c] !== MASKS[mask](r, c) ? 1 : 0)
      }
    }
    up = !up
  }
  const bytes: number[] = []
  for (let i = 0; i + 8 <= bits.length; i += 8) bytes.push(parseInt(bits.slice(i, i + 8).join(''), 2))
  return { mask, bytes }
}

describe('qr', () => {
  it('版本 1：尺寸 21、定位图形、数据可读回', () => {
    const m = qrMatrix('hello')
    expect(m.length).toBe(21)
    for (const [r, c] of [[0, 0], [0, 14], [14, 0]]) {
      expect(m[r][c] && m[r + 6][c + 6] && !m[r + 1][c + 1] && m[r + 3][c + 3]).toBe(true)
    }
    const { bytes } = readV1(m)
    expect(bytes[0]).toBe(0x40 | 0) // 模式 0100 + 长度高 4 位
    expect(bytes[0] >> 4).toBe(4)
    const len = ((bytes[0] & 15) << 4) | (bytes[1] >> 4)
    expect(len).toBe(5)
    const text = Array.from({ length: len }, (_, i) => String.fromCharCode(((bytes[1 + i] & 15) << 4) | (bytes[2 + i] >> 4))).join('')
    expect(text).toBe('hello')
  })

  it('otpauth 链接按长度自动升版本，超长抛错', () => {
    const uri = 'otpauth://totp/NovelGraph:fdc?secret=JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP&issuer=NovelGraph'
    const m = qrMatrix(uri)
    expect(m.length).toBe(41) // 版本 6
    expect(() => qrMatrix('x'.repeat(300))).toThrow('qr_too_long')
  })

  it('SVG 含 path 与 viewBox', () => {
    const s = qrSvg('abc')
    expect(s).toContain('<svg')
    expect(s).toContain('viewBox="0 0 29 29"')
  })
})
