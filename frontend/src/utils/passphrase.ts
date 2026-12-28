import { ZxcvbnFactory } from '@zxcvbn-ts/core'
import * as common from '@zxcvbn-ts/language-common'

const zx = new ZxcvbnFactory({ dictionary: { ...common.dictionary }, graphs: common.adjacencyGraphs })

export const MIN_PASSPHRASE_LEN = 12
export const MIN_SCORE = 3

export function passphraseCheck(p: string, userInputs: string[] = []): { ok: boolean; score: number; message: string } {
  if (p.length < MIN_PASSPHRASE_LEN) return { ok: false, score: 0, message: `加密口令至少 ${MIN_PASSPHRASE_LEN} 位` }
  const score = zx.check(p, userInputs).score
  if (score < MIN_SCORE) return { ok: false, score, message: '口令太容易被猜到，换一个更长或更随机的（评分需 ≥ 3）' }
  return { ok: true, score, message: '' }
}
