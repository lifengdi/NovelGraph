// 章节编辑的纯逻辑：段落哈希 → 改动段落、段落对比、字数、md 净化渲染。不碰 DOM 以外的东西，方便单测。
import DOMPurify from 'dompurify'
import { marked } from 'marked'
import { b64e, splitParagraphs } from '@/crypto'

/** 十六进制 → base64（para-hash 接口收 base64 字节；crypto.md 里的段落哈希是 hex）。 */
export function hexToB64(h: string): string {
  const u = new Uint8Array(h.length / 2)
  for (let i = 0; i < u.length; i++) u[i] = parseInt(h.slice(i * 2, i * 2 + 2), 16)
  return b64e(u)
}
export const b64ToHex = (s: string): string => Array.from(atob(s), (c) => c.charCodeAt(0).toString(16).padStart(2, '0')).join('')

/** 新旧段落哈希比较，返回新文中改动过（含新增）的段落序号。先去掉相同的头尾，剩下的中间段都算改动。 */
export function changedParas(oldH: string[], newH: string[]): number[] {
  let a = 0
  while (a < oldH.length && a < newH.length && oldH[a] === newH[a]) a++
  let b = 0
  while (b < oldH.length - a && b < newH.length - a && oldH[oldH.length - 1 - b] === newH[newH.length - 1 - b]) b++
  const out: number[] = []
  for (let i = a; i < newH.length - b; i++) out.push(i)
  return out
}

/** 汉字按字、其余按空白切词的字数；和后端明文世界 len("".join(plain.split())) 保持同一口径（去空白后的字符数）。 */
export const countWords = (md: string): number => [...md.replace(/\s/g, '')].length

export interface DiffRow {
  kind: 'same' | 'del' | 'add' | 'mod'
  left?: string
  right?: string
}
/** 段落级对比（LCS）。相邻的 del+add 合并成 mod 行，左右并排显示。 */
export function diffParagraphs(a: string, b: string): DiffRow[] {
  const x = splitParagraphs(a)
  const y = splitParagraphs(b)
  const n = x.length
  const m = y.length
  const dp: number[][] = Array.from({ length: n + 1 }, () => new Array<number>(m + 1).fill(0))
  for (let i = n - 1; i >= 0; i--) for (let j = m - 1; j >= 0; j--) dp[i][j] = x[i] === y[j] ? dp[i + 1][j + 1] + 1 : Math.max(dp[i + 1][j], dp[i][j + 1])
  const rows: DiffRow[] = []
  let i = 0
  let j = 0
  while (i < n || j < m) {
    if (i < n && j < m && x[i] === y[j]) {
      rows.push({ kind: 'same', left: x[i], right: y[j] })
      i++
      j++
    } else if (j < m && (i === n || dp[i][j + 1] >= dp[i + 1][j])) rows.push({ kind: 'add', right: y[j++] })
    else rows.push({ kind: 'del', left: x[i++] })
  }
  const out: DiffRow[] = []
  for (const r of rows) {
    const last = out[out.length - 1]
    if (last && r.kind === 'add' && last.kind === 'del') {
      last.kind = 'mod'
      last.right = r.right
    } else if (last && r.kind === 'del' && last.kind === 'add') {
      last.kind = 'mod'
      last.left = r.left
    } else out.push({ ...r })
  }
  return out
}

/** Markdown → 已净化的 HTML（DOMPurify）。所有"正文展示"都走这里。 */
export function renderMd(md: string): string {
  return DOMPurify.sanitize(marked.parse(md, { async: false, breaks: false }) as string, { USE_PROFILES: { html: true } })
}

/** 正文里 @名字 → id（名字取最长匹配）。 */
export function mentionedIds(md: string, names: Map<string, string>): string[] {
  const keys = [...names.keys()].sort((p, q) => q.length - p.length)
  const found = new Set<string>()
  if (!keys.length) return []
  const re = new RegExp('@(' + keys.map((k) => k.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|') + ')', 'g')
  for (const m of md.matchAll(re)) found.add(names.get(m[1])!)
  return [...found]
}
