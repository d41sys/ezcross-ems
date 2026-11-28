import { describe, it, expect, vi, afterEach } from 'vitest'
import { apiFetch, ApiError } from '@/lib/api'

function makeFetchResponse(
  status: number,
  body: unknown,
  ok: boolean,
): Response {
  return {
    ok,
    status,
    statusText: 'Error',
    json: () => Promise.resolve(body),
  } as unknown as Response
}

describe('apiFetch', () => {
  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('returns parsed JSON on a successful response', async () => {
    const data = { id: 1, name: 'Project Alpha' }
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(makeFetchResponse(200, data, true)))

    const result = await apiFetch('/projects')
    expect(result).toEqual(data)
  })

  it('throws ApiError on a non-ok response', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(makeFetchResponse(404, { detail: 'Not found' }, false)),
    )

    await expect(apiFetch('/missing')).rejects.toBeInstanceOf(ApiError)
  })

  it('ApiError has correct status and body', async () => {
    const errorBody = { detail: 'Unauthorized access' }
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(makeFetchResponse(401, errorBody, false)),
    )

    let caught: ApiError | null = null
    try {
      await apiFetch('/protected')
    } catch (err) {
      caught = err as ApiError
    }

    expect(caught).not.toBeNull()
    expect(caught!.status).toBe(401)
    expect(caught!.body).toEqual(errorBody)
  })

  it('returns null for 204 No Content responses', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue({
        ok: true,
        status: 204,
        json: () => Promise.resolve(null),
      } as unknown as Response),
    )

    const result = await apiFetch('/resource/1')
    expect(result).toBeNull()
  })

  it('sends Authorization header when token is provided', async () => {
    const mockFetch = vi.fn().mockResolvedValue(makeFetchResponse(200, {}, true))
    vi.stubGlobal('fetch', mockFetch)

    await apiFetch('/secure', { token: 'my-jwt-token' })

    const [, options] = mockFetch.mock.calls[0] as [string, RequestInit]
    const headers = options.headers as Record<string, string>
    expect(headers['Authorization']).toBe('Bearer my-jwt-token')
  })

  it('does not send Authorization header when no token provided', async () => {
    const mockFetch = vi.fn().mockResolvedValue(makeFetchResponse(200, {}, true))
    vi.stubGlobal('fetch', mockFetch)

    await apiFetch('/public')

    const [, options] = mockFetch.mock.calls[0] as [string, RequestInit]
    const headers = options.headers as Record<string, string>
    expect(headers['Authorization']).toBeUndefined()
  })

  it('sends Content-Type application/json header', async () => {
    const mockFetch = vi.fn().mockResolvedValue(makeFetchResponse(200, {}, true))
    vi.stubGlobal('fetch', mockFetch)

    await apiFetch('/data')

    const [, options] = mockFetch.mock.calls[0] as [string, RequestInit]
    const headers = options.headers as Record<string, string>
    expect(headers['Content-Type']).toBe('application/json')
  })

  it('includes the API base URL in the fetch call', async () => {
    const mockFetch = vi.fn().mockResolvedValue(makeFetchResponse(200, {}, true))
    vi.stubGlobal('fetch', mockFetch)

    await apiFetch('/projects/1')

    const [url] = mockFetch.mock.calls[0] as [string]
    expect(url).toContain('/api/v1/projects/1')
  })
})

describe('ApiError', () => {
  it('extends Error', () => {
    const err = new ApiError(500, { detail: 'Server error' })
    expect(err).toBeInstanceOf(Error)
  })

  it('has name "ApiError"', () => {
    const err = new ApiError(400, { detail: 'Bad request' })
    expect(err.name).toBe('ApiError')
  })

  it('exposes status on the instance', () => {
    const err = new ApiError(422, { detail: 'Unprocessable' })
    expect(err.status).toBe(422)
  })

  it('exposes body on the instance', () => {
    const body = { detail: 'Validation failed', errors: ['field required'] }
    const err = new ApiError(422, body)
    expect(err.body).toEqual(body)
  })
})
