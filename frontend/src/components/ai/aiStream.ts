// 问答 / 正文检索的浏览器侧流程（crypto.md 第 5、6 节）：
// reserve 拿 task_id → 用 DEK 加密问题（AAD task|id|0|kv）→ 经网关 SSE → 逐块解密（AAD task|id|i|kv）。
import { api } from '@/api/client'
import { postSse } from '@/api/sse'
import { aad, b64d, b64e, openText, sealText, type Dek } from '@/crypto'

export interface Source { kind: 'entity' | 'chapter' | string; id: string; no?: number }
export interface AskParams {
  worldId: string
  kind: 'ask' | 'search-body'
  dek: Dek
  keyVersion: number
  question: string
  scope: 'book' | 'world'
  bookId: string | null
  maxChapter: number | null
}
export interface AskHandlers {
  onTask?: (id: number) => void
  onNoDevice?: () => void
  /** 解密后的回答片段（按 seq 顺序拼接后给出累计文本）。 */
  onText?: (full: string) => void
  onDone?: (sources: Source[]) => void
  /** search-body 的解密结果（JSON 文本）。 */
  onResult?: (plain: string) => void
  onError?: (msg: string) => void
}

/** 开始一次流式请求，返回 cancel()。完成（done/result/error/断开）时 promise 结束。 */
export function startAsk(p: AskParams, h: AskHandlers): { cancel: () => Promise<void>; done: Promise<void> } {
  const ctl = new AbortController()
  let taskId = 0
  let finished = false
  const cancel = async () => {
    ctl.abort()
    if (taskId && !finished) await api.post(`/worlds/${p.worldId}/ai/tasks/${taskId}/cancel`, undefined, { quiet: true }).catch(() => undefined)
  }
  const run = async () => {
    try {
      const { task_id } = await api.post<{ task_id: number }>(`/worlds/${p.worldId}/ai/tasks/reserve`)
      taskId = task_id
      h.onTask?.(task_id)
      const plain = JSON.stringify({ question: p.question, scope: p.scope, book_id: p.bookId, max_chapter: p.maxChapter })
      const sealed = await sealText(p.dek, plain, aad.task(task_id, 0, p.keyVersion))
      const chunks = new Map<number, string>()
      let next = 1
      let text = ''
      const flush = () => {
        while (chunks.has(next)) { text += chunks.get(next)!; chunks.delete(next); next++ }
        h.onText?.(text)
      }
      const handle = async (e: { event: string; data: string }) => {
        const d = e.data ? JSON.parse(e.data) : {}
        if (e.event === 'no_device') h.onNoDevice?.()
        else if (e.event === 'chunk') {
          chunks.set(d.seq, await openText(p.dek, b64d(d.cipher), b64d(d.nonce), aad.task(task_id, d.seq, p.keyVersion)))
          flush()
        } else if (e.event === 'result') {
          finished = true
          h.onResult?.(await openText(p.dek, b64d(d.cipher), b64d(d.nonce), aad.task(task_id, 1, p.keyVersion)))
        } else if (e.event === 'done') {
          finished = true
          h.onDone?.(d.sources ?? [])
        } else if (e.event === 'error') {
          finished = true
          h.onError?.(d.error ?? '出错了')
        }
      }
      // 事件要按到达顺序串行处理（解密是异步的）
      let chain: Promise<void> = Promise.resolve()
      await postSse(
        `/worlds/${p.worldId}/ai/${p.kind}`,
        { task_id, cipher: b64e(sealed.cipher), nonce: b64e(sealed.nonce), key_version: p.keyVersion, scope: p.scope, book_id: p.bookId, max_chapter: p.maxChapter },
        (e) => { chain = chain.then(() => handle(e)).catch((err) => h.onError?.((err as Error).message)) },
        ctl.signal,
      )
      await chain
      if (!finished && !ctl.signal.aborted) h.onError?.('连接中断，没有收到完整回答')
    } catch (e) {
      if ((e as Error).name !== 'AbortError') h.onError?.((e as Error).message)
    }
  }
  return { cancel, done: run() }
}
