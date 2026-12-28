// 极小的 QR 码编码器：字节模式、纠错等级 M、版本 1–10（最多 213 字节，够放 otpauth:// 链接）。
// shortcut: 不支持更长内容与其他纠错等级；要放更长内容时扩充 BLOCKS / ALIGN 表即可。

// 每个版本：[每块纠错码字数, [[块数, 每块数据码字数], ...]]
const BLOCKS: Array<[number, Array<[number, number]>]> = [
  [10, [[1, 16]]],
  [16, [[1, 28]]],
  [26, [[1, 44]]],
  [18, [[2, 32]]],
  [24, [[2, 43]]],
  [16, [[4, 27]]],
  [18, [[4, 31]]],
  [22, [[2, 38], [2, 39]]],
  [22, [[3, 36], [2, 37]]],
  [26, [[4, 43], [1, 44]]],
]
const ALIGN: number[][] = [[], [6, 18], [6, 22], [6, 26], [6, 30], [6, 34], [6, 22, 38], [6, 24, 42], [6, 26, 46], [6, 28, 50]]

const dataCapacity = (v: number) => BLOCKS[v - 1][1].reduce((s, [n, k]) => s + n * k, 0)

// ---- GF(256) 与 Reed-Solomon ----
const EXP = new Uint8Array(512)
const LOG = new Uint8Array(256)
for (let i = 0, x = 1; i < 255; i++) {
  EXP[i] = x
  LOG[x] = i
  x <<= 1
  if (x & 0x100) x ^= 0x11d
}
for (let i = 255; i < 512; i++) EXP[i] = EXP[i - 255]
const gmul = (a: number, b: number) => (a && b ? EXP[LOG[a] + LOG[b]] : 0)

function rsGenerator(deg: number): number[] {
  let g = [1]
  for (let i = 0; i < deg; i++) {
    const next = new Array(g.length + 1).fill(0)
    for (let j = 0; j < g.length; j++) {
      next[j] ^= g[j]
      next[j + 1] ^= gmul(g[j], EXP[i])
    }
    g = next
  }
  return g // 最高次项在前，首项为 1
}

function rsRemainder(data: number[], deg: number): number[] {
  const g = rsGenerator(deg)
  const rem = new Array(deg).fill(0)
  for (const b of data) {
    const f = b ^ rem[0]
    rem.shift()
    rem.push(0)
    for (let i = 0; i < deg; i++) rem[i] ^= gmul(g[i + 1], f)
  }
  return rem
}

// ---- 数据码字 ----
function buildCodewords(bytes: Uint8Array, ver: number): number[] {
  const bits: number[] = []
  const push = (val: number, n: number) => {
    for (let i = n - 1; i >= 0; i--) bits.push((val >>> i) & 1)
  }
  push(0b0100, 4)
  push(bytes.length, ver <= 9 ? 8 : 16)
  for (const b of bytes) push(b, 8)
  const cap = dataCapacity(ver) * 8
  push(0, Math.min(4, cap - bits.length))
  while (bits.length % 8) bits.push(0)
  const out: number[] = []
  for (let i = 0; i < bits.length; i += 8) out.push(parseInt(bits.slice(i, i + 8).join(''), 2))
  for (let pad = 0xec; out.length < dataCapacity(ver); pad ^= 0xec ^ 0x11) out.push(pad)

  const [ecLen, groups] = BLOCKS[ver - 1]
  const dataBlocks: number[][] = []
  let pos = 0
  for (const [n, k] of groups) for (let i = 0; i < n; i++, pos += k) dataBlocks.push(out.slice(pos, pos + k))
  const ecBlocks = dataBlocks.map((b) => rsRemainder(b, ecLen))
  const res: number[] = []
  const maxK = Math.max(...dataBlocks.map((b) => b.length))
  for (let i = 0; i < maxK; i++) for (const b of dataBlocks) if (i < b.length) res.push(b[i])
  for (let i = 0; i < ecLen; i++) for (const b of ecBlocks) res.push(b[i])
  return res
}

// ---- 矩阵 ----
/** BCH 余数：val 左移 deg 位后对 poly 取模。 */
const bch = (val: number, poly: number) => {
  const deg = Math.floor(Math.log2(poly))
  let r = val << deg
  for (let i = Math.floor(Math.log2(r)); i >= deg; i--) if ((r >>> i) & 1) r ^= poly << (i - deg)
  return r
}

const MASKS: Array<(r: number, c: number) => boolean> = [
  (r, c) => (r + c) % 2 === 0,
  (r) => r % 2 === 0,
  (_r, c) => c % 3 === 0,
  (r, c) => (r + c) % 3 === 0,
  (r, c) => (Math.floor(r / 2) + Math.floor(c / 3)) % 2 === 0,
  (r, c) => ((r * c) % 2) + ((r * c) % 3) === 0,
  (r, c) => (((r * c) % 2) + ((r * c) % 3)) % 2 === 0,
  (r, c) => (((r + c) % 2) + ((r * c) % 3)) % 2 === 0,
]

function penalty(m: boolean[][]): number {
  const n = m.length
  let p = 0
  const runs = (line: boolean[]) => {
    let s = 0
    let run = 1
    for (let i = 1; i <= line.length; i++) {
      if (i < line.length && line[i] === line[i - 1]) run++
      else {
        if (run >= 5) s += run - 2
        run = 1
      }
    }
    return s
  }
  const pat = [true, false, true, true, true, false, true]
  const finder = (line: boolean[]) => {
    let s = 0
    for (let i = 0; i + 7 <= line.length; i++) {
      if (!pat.every((v, k) => line[i + k] === v)) continue
      const before = i >= 4 && line.slice(i - 4, i).every((x) => !x)
      const after = i + 11 <= line.length && line.slice(i + 7, i + 11).every((x) => !x)
      if (before || after) s += 40
    }
    return s
  }
  for (let i = 0; i < n; i++) {
    const row = m[i]
    const col = m.map((r) => r[i])
    p += runs(row) + runs(col) + finder(row) + finder(col)
  }
  for (let r = 0; r < n - 1; r++)
    for (let c = 0; c < n - 1; c++) if (m[r][c] === m[r][c + 1] && m[r][c] === m[r + 1][c] && m[r][c] === m[r + 1][c + 1]) p += 3
  let dark = 0
  for (const r of m) for (const v of r) if (v) dark++
  p += Math.floor(Math.abs((dark * 100) / (n * n) - 50) / 5) * 10
  return p
}

function build(codewords: number[], ver: number): boolean[][] {
  const n = ver * 4 + 17
  const mod: boolean[][] = Array.from({ length: n }, () => new Array(n).fill(false))
  const fn: boolean[][] = Array.from({ length: n }, () => new Array(n).fill(false))
  const set = (r: number, c: number, v: boolean) => {
    if (r < 0 || c < 0 || r >= n || c >= n) return
    mod[r][c] = v
    fn[r][c] = true
  }
  // 定位图形 + 分隔带
  for (const [r0, c0] of [[0, 0], [0, n - 7], [n - 7, 0]]) {
    for (let dr = -1; dr <= 7; dr++)
      for (let dc = -1; dc <= 7; dc++) {
        const d = Math.max(Math.abs(dr - 3), Math.abs(dc - 3))
        set(r0 + dr, c0 + dc, d !== 2 && d !== 4)
      }
  }
  // 校正图形
  const al = ALIGN[ver - 1]
  for (const r of al)
    for (const c of al) {
      if ((r === 6 && c === 6) || (r === 6 && c === al[al.length - 1]) || (c === 6 && r === al[al.length - 1])) continue
      for (let dr = -2; dr <= 2; dr++) for (let dc = -2; dc <= 2; dc++) set(r + dr, c + dc, Math.max(Math.abs(dr), Math.abs(dc)) !== 1)
    }
  // 定时图形
  for (let i = 8; i < n - 8; i++) {
    set(6, i, i % 2 === 0)
    set(i, 6, i % 2 === 0)
  }
  // 版本信息
  if (ver >= 7) {
    const v = (ver << 12) | bch(ver, 0x1f25)
    for (let i = 0; i < 18; i++) {
      const bit = ((v >>> i) & 1) === 1
      const a = n - 11 + (i % 3)
      const b = Math.floor(i / 3)
      set(b, a, bit)
      set(a, b, bit)
    }
  }
  // 预留格式信息区（先占位，后面写入）与暗模块
  const reserveFormat = (mask: number) => {
    const f = (((0b00 << 3) | mask) << 10) | bch((0b00 << 3) | mask, 0x537) // M 级 = 00
    const fmt = f ^ 0x5412
    const bit = (i: number) => ((fmt >>> i) & 1) === 1
    for (let i = 0; i <= 5; i++) set(i, 8, bit(i))
    set(7, 8, bit(6))
    set(8, 8, bit(7))
    set(8, 7, bit(8))
    for (let i = 9; i < 15; i++) set(8, 14 - i, bit(i))
    for (let i = 0; i < 8; i++) set(8, n - 1 - i, bit(i))
    for (let i = 8; i < 15; i++) set(n - 15 + i, 8, bit(i))
    set(n - 8, 8, true)
  }
  reserveFormat(0)

  // 放数据（之字形）
  const bitsArr: boolean[] = []
  for (const cw of codewords) for (let i = 7; i >= 0; i--) bitsArr.push(((cw >>> i) & 1) === 1)
  const cells: Array<[number, number]> = []
  let up = true
  for (let right = n - 1; right >= 1; right -= 2) {
    if (right === 6) right = 5
    for (let k = 0; k < n; k++) {
      const r = up ? n - 1 - k : k
      for (let j = 0; j < 2; j++) {
        const c = right - j
        if (!fn[r][c]) cells.push([r, c])
      }
    }
    up = !up
  }
  cells.forEach(([r, c], i) => {
    mod[r][c] = bitsArr[i] ?? false
  })

  // 选最佳掩码
  let best: boolean[][] | null = null
  let bestScore = Infinity
  for (let mask = 0; mask < 8; mask++) {
    const m = mod.map((row) => row.slice())
    for (const [r, c] of cells) if (MASKS[mask](r, c)) m[r][c] = !m[r][c]
    // 写入格式信息
    const f = ((0 << 3) | mask) << 10 | bch((0 << 3) | mask, 0x537)
    const fmt = f ^ 0x5412
    const bit = (i: number) => ((fmt >>> i) & 1) === 1
    for (let i = 0; i <= 5; i++) m[i][8] = bit(i)
    m[7][8] = bit(6)
    m[8][8] = bit(7)
    m[8][7] = bit(8)
    for (let i = 9; i < 15; i++) m[8][14 - i] = bit(i)
    for (let i = 0; i < 8; i++) m[8][n - 1 - i] = bit(i)
    for (let i = 8; i < 15; i++) m[n - 15 + i][8] = bit(i)
    m[n - 8][8] = true
    const s = penalty(m)
    if (s < bestScore) {
      bestScore = s
      best = m
    }
  }
  return best!
}

/** 编码为布尔矩阵（true = 深色模块），不含静区。 */
export function qrMatrix(text: string): boolean[][] {
  const bytes = new TextEncoder().encode(text)
  let ver = 1
  const need = (v: number) => bytes.length + (v <= 9 ? 2 : 3) <= dataCapacity(v)
  while (ver <= 10 && !need(ver)) ver++
  if (ver > 10) throw new Error('qr_too_long')
  return build(buildCodewords(bytes, ver), ver)
}

/** 生成 SVG 字符串（带 4 模块静区，白底黑码）。 */
export function qrSvg(text: string, scale = 4): string {
  const m = qrMatrix(text)
  const q = 4
  const size = m.length + q * 2
  let d = ''
  m.forEach((row, r) =>
    row.forEach((v, c) => {
      if (v) d += `M${c + q} ${r + q}h1v1h-1z`
    }),
  )
  const px = size * scale
  return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${size} ${size}" width="${px}" height="${px}" shape-rendering="crispEdges" role="img" aria-label="二维码"><rect width="${size}" height="${size}" fill="#fff"/><path d="${d}" fill="#000"/></svg>`
}
