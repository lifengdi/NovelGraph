// POST + ReadableStream 解析 text/event-stream（EventSource 只能 GET，问答要 POST）。
import { ApiError, buildHeaders, API_BASE } from './client'

export interface SseEvent {
  event: string
  data: string
}

/** 纯函数：把累积的文本切成完整事件，返回事件和剩余部分。 */
export function parseSse(buffer: string): { events: SseEvent[]; rest: string } {
  const events: SseEvent[] = []
  const norm = buffer.replace(/\r\n/g, '\n')
  const parts = norm.split('\n\n')
  const rest = parts.pop() ?? ''
  for (const block of parts) {
    let event = 'message'
    const data: string[] = []
    for (const line of block.split('\n')) {
      if (!line || line.startsWith(':')) continue
      const i = line.indexOf(':')
      const k = i < 0 ? line : line.slice(0, i)
      const v = i < 0 ? '' : line.slice(i + 1).replace(/^ /, '')
      if (k === 'event') event = v
      else if (k === 'data') data.push(v)
    }
    if (data.length || event !== 'message') events.push({ event, data: data.join('\n') })
  }
  return { events, rest }
}

export async function postSse(
  path: string,
  body: unknown,
  onEvent: (e: SseEvent) => void,
  signal?: AbortSignal,
): Promise<void> {
  const res = await fetch(path.startsWith('/api/') ? path : API_BASE + path, {
    method: 'POST',
    credentials: 'same-origin',
    headers: { ...buildHeaders('POST', { body }), Accept: 'text/event-stream' },
    body: JSON.stringify(body),
    signal,
  })
  if (!res.ok || !res.body) {
    let j: { code?: string; message?: string; details?: Record<string, unknown> } = {}
    try {
      j = await res.json()
    } catch {
      /* ignore */
    }
    throw new ApiError(res.status, j.code ?? 'http_' + res.status, j.message ?? res.statusText, j.details)
  }
  const reader = res.body.pipeThrough(new TextDecoderStream()).getReader()
  let buf = ''
  for (;;) {
    const { value, done } = await reader.read()
    if (done) break
    buf += value
    const { events, rest } = parseSse(buf)
    buf = rest
    events.forEach(onEvent)
  }
  if (buf.trim()) parseSse(buf + '\n\n').events.forEach(onEvent)
}
