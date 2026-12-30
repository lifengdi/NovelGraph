import { busyEnd, busyStart } from '@/composables/useBusy'
// fetch 包装：cookie、X-CSRF-Token、If-Match、统一错误、401/409/429 处理。
export const API_BASE = '/api/v1'

export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
    public details: Record<string, unknown> = {},
  ) {
    super(message)
    this.name = 'ApiError'
  }
}

/** 409 version_conflict：用户在弹窗里的选择，以及服务端给的当前数据。 */
export class ConflictError extends ApiError {
  constructor(
    message: string,
    public current: unknown,
    public choice: 'reload' | 'compare' | 'cancel',
  ) {
    super(409, 'version_conflict', message, { current })
    this.name = 'ConflictError'
  }
}

export interface ApiHooks {
  /** 401：未登录或会话过期。 */
  onUnauthenticated?: (code: string) => void
  /** 401 mfa_required：只过了密码，要两步验证。 */
  onMfaRequired?: () => void
  /** 409：弹窗让用户选"刷新 / 对比"，返回选择。 */
  onConflict?: (current: unknown) => Promise<'reload' | 'compare' | 'cancel'>
  /** 429 等需要提示的消息。 */
  onNotice?: (type: 'warning' | 'error', msg: string) => void
}
export const hooks: ApiHooks = {}

let csrf = ''
export const setCsrf = (t: string) => {
  csrf = t
}
export const getCsrf = () => csrf

export interface ReqOpts {
  query?: Record<string, string | number | boolean | null | undefined>
  body?: unknown
  /** 写操作的乐观锁版本，发成 If-Match。 */
  version?: number
  signal?: AbortSignal
  /** 登录、两步验证这类自己处理 401 的请求。 */
  noAuthRedirect?: boolean
  /** 不弹 429/网络错误提示。 */
  quiet?: boolean
  headers?: Record<string, string>
}

function url(path: string, query?: ReqOpts['query']): string {
  const u = path.startsWith('/api/') ? path : API_BASE + path
  if (!query) return u
  const q = new URLSearchParams()
  for (const [k, v] of Object.entries(query)) if (v !== undefined && v !== null) q.set(k, String(v))
  const s = q.toString()
  return s ? `${u}?${s}` : u
}

export function buildHeaders(method: string, o: ReqOpts = {}): Record<string, string> {
  const h: Record<string, string> = { Accept: 'application/json', ...o.headers }
  if (o.body !== undefined && !(o.body instanceof FormData)) h['Content-Type'] = 'application/json'
  if (method !== 'GET' && method !== 'HEAD' && csrf) h['X-CSRF-Token'] = csrf
  if (o.version !== undefined) h['If-Match'] = String(o.version)
  return h
}

async function toError(res: Response): Promise<ApiError> {
  let j: { code?: string; message?: string; details?: Record<string, unknown> } = {}
  try {
    j = await res.json()
  } catch {
    /* 非 JSON */
  }
  return new ApiError(res.status, j.code ?? 'http_' + res.status, j.message ?? res.statusText, j.details ?? {})
}

export async function request<T = unknown>(method: string, path: string, o: ReqOpts = {}): Promise<T> {
  busyStart()
  try {
    return await doRequest<T>(method, path, o)
  } finally {
    busyEnd()
  }
}

async function doRequest<T>(method: string, path: string, o: ReqOpts): Promise<T> {
  let res: Response
  try {
    res = await fetch(url(path, o.query), {
      method,
      credentials: 'same-origin',
      headers: buildHeaders(method, o),
      body: o.body === undefined ? undefined : o.body instanceof FormData ? o.body : JSON.stringify(o.body),
      signal: o.signal,
    })
  } catch (e) {
    if ((e as Error).name === 'AbortError') throw e
    if (!o.quiet) hooks.onNotice?.('error', '网络连接失败，请检查后端是否在运行')
    throw new ApiError(0, 'network', '网络连接失败')
  }
  if (res.ok) {
    if (res.status === 204) return undefined as T
    const ct = res.headers.get('content-type') ?? ''
    return (ct.includes('json') ? await res.json() : await res.text()) as T
  }
  const err = await toError(res)
  if (res.status === 401 && !o.noAuthRedirect) {
    if (err.code === 'mfa_required') hooks.onMfaRequired?.()
    else if (err.code === 'unauthenticated') hooks.onUnauthenticated?.(err.code)
  }
  if (res.status === 409 && err.code === 'version_conflict') {
    const current = err.details.current
    const choice = (await hooks.onConflict?.(current)) ?? 'cancel'
    throw new ConflictError(err.message, current, choice)
  }
  if (res.status === 429 && !o.quiet) {
    const ra = res.headers.get('retry-after')
    hooks.onNotice?.('warning', err.message || '请求太频繁，请稍后再试' + (ra ? `（${ra} 秒后）` : ''))
  }
  throw err
}

export const api = {
  get: <T = unknown>(p: string, o?: ReqOpts) => request<T>('GET', p, o),
  post: <T = unknown>(p: string, body?: unknown, o?: ReqOpts) => request<T>('POST', p, { ...o, body }),
  put: <T = unknown>(p: string, body?: unknown, o?: ReqOpts) => request<T>('PUT', p, { ...o, body }),
  patch: <T = unknown>(p: string, body?: unknown, o?: ReqOpts) => request<T>('PATCH', p, { ...o, body }),
  del: <T = unknown>(p: string, o?: ReqOpts) => request<T>('DELETE', p, o),
}
