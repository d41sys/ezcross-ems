import { buildApiUrl } from '@/lib/api-url'

function formatFastApiValidationDetail(detail: unknown[]): string | null {
  const parts: string[] = []
  for (const entry of detail) {
    if (typeof entry !== 'object' || entry === null) continue
    const record = entry as { loc?: unknown; msg?: unknown }
    if (typeof record.msg !== 'string') continue
    const msg = record.msg.trim()
    if (msg.length === 0) continue

    let locPrefix = ''
    if (Array.isArray(record.loc)) {
      const segments = record.loc
        .filter((part): part is string | number => typeof part === 'string' || typeof part === 'number')
        .map((part) => String(part).trim())
        .filter((part) => part.length > 0)
      if (segments.length > 0) locPrefix = `${segments.join('.')}: `
    }
    parts.push(`${locPrefix}${msg}`)
  }
  return parts.length > 0 ? parts.join('; ') : null
}

function formatApiErrorMessage(status: number, body: unknown): string {
  const detail = (body as { detail?: unknown } | null | undefined)?.detail
  if (typeof detail === 'string') {
    const trimmed = detail.trim()
    if (trimmed.length > 0) return trimmed
  } else if (Array.isArray(detail)) {
    const formatted = formatFastApiValidationDetail(detail)
    if (formatted) return formatted
  }
  return `API error ${status}`
}

export function isValidWorkspaceId(workspaceId: unknown): workspaceId is number {
  return typeof workspaceId === 'number' && Number.isInteger(workspaceId) && workspaceId > 0
}

/**
 * Merge base headers with any valid `HeadersInit` (`Headers`, `[string, string][]`, or plain object)
 * into a plain `Record<string, string>`, deduplicating header names case-insensitively so later
 * values cleanly replace earlier ones.
 */
export function mergeHeaders(
  base: Record<string, string>,
  extra?: HeadersInit,
): Record<string, string> {
  const result: Record<string, string> = {}
  const keyByLower = new Map<string, string>()

  const setHeader = (key: string, value: string): void => {
    const lower = key.toLowerCase()
    const existing = keyByLower.get(lower)
    if (existing !== undefined && existing !== key) {
      delete result[existing]
    }
    result[key] = value
    keyByLower.set(lower, key)
  }

  for (const [key, value] of Object.entries(base)) {
    if (value !== undefined) setHeader(key, value)
  }

  if (!extra) return result

  if (Array.isArray(extra)) {
    for (const [key, value] of extra) {
      if (value !== undefined) setHeader(key, value)
    }
  } else if (
    (typeof Headers !== 'undefined' && extra instanceof Headers) ||
    typeof (extra as Headers).forEach === 'function'
  ) {
    ;(extra as Headers).forEach((value, key) => {
      setHeader(key, value)
    })
  } else {
    for (const [key, value] of Object.entries(extra)) {
      if (value !== undefined) setHeader(key, value)
    }
  }

  return result
}

export async function readErrorBody(res: Response): Promise<unknown> {
  return typeof res.json === 'function'
    ? res.json().catch(() => ({ detail: res.statusText }))
    : { detail: res.statusText }
}

export class ApiError extends Error {
  constructor(
    public readonly status: number,
    public readonly body: unknown,
  ) {
    // FastAPI's string or 422 array `detail` is the user-facing reason; otherwise fall back to status.
    super(formatApiErrorMessage(status, body))
    this.name = 'ApiError'
  }
}

export type ApiFetchOptions = RequestInit & {
  token?: string
  /** Workspace ID — adds X-Workspace-ID header for workspace-scoped endpoints */
  workspaceId?: number
}

export async function apiFetch<T>(
  path: string,
  options: ApiFetchOptions = {},
): Promise<T> {
  const { token, workspaceId, ...fetchOptions } = options
  const isFormData = typeof FormData !== 'undefined' && fetchOptions.body instanceof FormData
  const baseHeaders: Record<string, string> = {
    ...(isFormData ? {} : { 'Content-Type': 'application/json' }),
    ...(token ? { Authorization: `Bearer ${token}` } : {}),
    ...(isValidWorkspaceId(workspaceId) ? { 'X-Workspace-ID': String(workspaceId) } : {}),
  }
  const res = await fetch(buildApiUrl(path), {
    credentials: 'omit',
    ...fetchOptions,
    headers: mergeHeaders(baseHeaders, fetchOptions.headers),
  })

  if (!res.ok) {
    throw new ApiError(res.status, await readErrorBody(res))
  }

  if (
    res.status === 204 ||
    res.status === 205 ||
    res.headers?.get?.('content-length')?.trim() === '0'
  ) {
    return null as T
  }
  return res.json() as Promise<T>
}

const PAGE_SIZE = 100

/** Reads every page of a list that takes `skip` and `limit`. */
export async function apiFetchAll<T>(path: string, options: ApiFetchOptions = {}): Promise<T[]> {
  const rows: T[] = []
  for (;;) {
    const page = await apiFetch<T[]>(
      `${path}${path.includes('?') ? '&' : '?'}skip=${rows.length}&limit=${PAGE_SIZE}`,
      options,
    )
    rows.push(...page)
    if (page.length < PAGE_SIZE) return rows
  }
}

export async function apiFetchBlob(
  path: string,
  options: ApiFetchOptions = {},
): Promise<Blob> {
  const { token, workspaceId, ...fetchOptions } = options
  const baseHeaders: Record<string, string> = {
    ...(token ? { Authorization: `Bearer ${token}` } : {}),
    ...(isValidWorkspaceId(workspaceId) ? { 'X-Workspace-ID': String(workspaceId) } : {}),
  }
  const res = await fetch(buildApiUrl(path), {
    credentials: 'omit',
    ...fetchOptions,
    headers: mergeHeaders(baseHeaders, fetchOptions.headers),
  })

  if (!res.ok) {
    throw new ApiError(res.status, await readErrorBody(res))
  }

  return res.blob()
}
