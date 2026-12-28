import { describe, expect, it } from 'vitest'
import { parseSse } from './sse'
import { buildHeaders, setCsrf } from './client'

describe('parseSse', () => {
  it('切出完整事件，保留不完整的尾巴', () => {
    const r = parseSse('event: queued\ndata: {"task_id":1}\n\nevent: chunk\ndata: {"seq"')
    expect(r.events).toEqual([{ event: 'queued', data: '{"task_id":1}' }])
    expect(r.rest).toBe('event: chunk\ndata: {"seq"')
  })
  it('支持 CRLF、注释行、多行 data', () => {
    const r = parseSse(': ping\r\n\r\ndata: a\r\ndata: b\r\n\r\n')
    expect(r.events).toEqual([{ event: 'message', data: 'a\nb' }])
  })
})

describe('buildHeaders', () => {
  it('写操作带 CSRF 与 If-Match，GET 不带 CSRF', () => {
    setCsrf('tok')
    expect(buildHeaders('PUT', { body: {}, version: 3 })).toMatchObject({ 'X-CSRF-Token': 'tok', 'If-Match': '3', 'Content-Type': 'application/json' })
    expect(buildHeaders('GET')['X-CSRF-Token']).toBeUndefined()
  })
})
