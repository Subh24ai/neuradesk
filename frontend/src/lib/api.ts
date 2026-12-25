import { apiError } from './errors'

export const OFFLINE = 'Can’t reach NeuraDesk. Check your connection and try again.'
const SERVER_FAULT = 'NeuraDesk has a problem on our side. Try again in a minute.'
const TOO_MANY = 'Too many attempts. Wait a minute, then try again.'

export type ApiResult<T> =
  | { ok: true; data: T }
  | { ok: false; status: number; error: string; code?: string }

interface Options {
  method?: 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE'
  json?: unknown
  form?: FormData
  /** Shown when the server refuses without saying why. */
  fallback?: string
}

/**
 * Call the API. Never throws: being offline, a server fault and a refusal all come
 * back as `{ ok: false, error }`, so no page can be left loading for ever.
 */
export async function api<T = unknown>(path: string, token: string | null, opts: Options = {}): Promise<ApiResult<T>> {
  const headers: Record<string, string> = {}
  if (token) headers.Authorization = `Bearer ${token}`
  if (opts.json !== undefined) headers['Content-Type'] = 'application/json'
  let res: Response
  try {
    res = await fetch(path, {
      method: opts.method ?? 'GET',
      headers,
      body: opts.form ?? (opts.json !== undefined ? JSON.stringify(opts.json) : undefined),
    })
  } catch {
    return { ok: false, status: 0, error: OFFLINE }
  }
  const body: unknown = await res.json().catch(() => null)
  if (res.ok) return { ok: true, data: body as T }
  const fallback = res.status >= 500 ? SERVER_FAULT : res.status === 429 ? TOO_MANY : opts.fallback ?? 'That didn’t work. Try again.'
  return {
    ok: false,
    status: res.status,
    error: apiError(body, fallback),
    code: (body as { detail?: { code?: string } } | null)?.detail?.code,
  }
}
