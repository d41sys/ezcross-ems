import { buildApiUrl } from '@/lib/api-url'

export class ApiError extends Error {
  constructor(
    public readonly status: number,
    public readonly body: unknown,
  ) {
    // FastAPI's string `detail` is the user-facing reason (e.g. a 422 run check); otherwise the status.
    const detail = (body as { detail?: unknown } | null)?.detail
    super(typeof detail === 'string' ? detail : `API error ${status}`)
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
  const res = await fetch(buildApiUrl(path), {
    credentials: 'omit',
    ...fetchOptions,
    headers: {
      ...(isFormData ? {} : { 'Content-Type': 'application/json' }),
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
      ...(workspaceId ? { 'X-Workspace-ID': String(workspaceId) } : {}),
      ...(fetchOptions.headers as Record<string, string> | undefined),
    },
  })

  if (!res.ok) {
    const body: unknown = typeof res.json === 'function'
      ? await res.json().catch(() => ({ detail: res.statusText }))
      : { detail: res.statusText }
    throw new ApiError(res.status, body)
  }

  if (res.status === 204) return null as T
  return res.json() as Promise<T>
}

export async function apiFetchBlob(
  path: string,
  options: ApiFetchOptions = {},
): Promise<Blob> {
  const { token, workspaceId, ...fetchOptions } = options
  const res = await fetch(buildApiUrl(path), {
    credentials: 'omit',
    ...fetchOptions,
    headers: {
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
      ...(workspaceId ? { 'X-Workspace-ID': String(workspaceId) } : {}),
      ...(fetchOptions.headers as Record<string, string> | undefined),
    },
  })

  if (!res.ok) {
    const body: unknown = typeof res.json === 'function'
      ? await res.json().catch(() => ({ detail: res.statusText }))
      : { detail: res.statusText }
    throw new ApiError(res.status, body)
  }

  return res.blob()
}
