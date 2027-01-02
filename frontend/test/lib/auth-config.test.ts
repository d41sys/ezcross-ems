import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const { nextAuthMock } = vi.hoisted(() => ({
  nextAuthMock: vi.fn(() => ({
    auth: vi.fn(),
    handlers: {},
    signIn: vi.fn(),
    signOut: vi.fn(),
  })),
}))

vi.mock('next-auth', () => ({
  default: nextAuthMock,
  CredentialsSignin: class extends Error {
    code = 'credentials'
  },
}))
vi.mock('next-auth/providers/credentials', () => ({
  default: vi.fn((config: unknown) => config),
}))
vi.mock('@/lib/api-url', () => ({
  buildApiUrl: vi.fn((path: string) => `http://backend.test${path}`),
  getServerApiBaseUrl: vi.fn(() => 'http://127.0.0.1:8000/api/v1'),
}))

describe('Auth.js session cookie configuration', () => {
  beforeEach(() => {
    vi.resetModules()
    nextAuthMock.mockClear()
  })

  afterEach(() => {
    vi.unstubAllEnvs()
    vi.restoreAllMocks()
  })

  it('uses a DigiRES-specific cookie name outside production', async () => {
    vi.stubEnv('NODE_ENV', 'development')

    await import('@/lib/auth')

    expect(nextAuthMock).toHaveBeenCalledWith(
      expect.objectContaining({
        cookies: {
          sessionToken: {
            name: 'digires.authjs.session-token',
          },
        },
        useSecureCookies: false,
      }),
    )
  })

  it('retains the secure cookie prefix in production', async () => {
    vi.stubEnv('NODE_ENV', 'production')

    await import('@/lib/auth')

    expect(nextAuthMock).toHaveBeenCalledWith(
      expect.objectContaining({
        cookies: {
          sessionToken: {
            name: '__Secure-digires.authjs.session-token',
          },
        },
        useSecureCookies: true,
      }),
    )
  })

  it('gives the session the signed-in user id from the token', async () => {
    await import('@/lib/auth')
    const { callbacks } = (nextAuthMock.mock.calls[0] as unknown[])[0] as {
      callbacks: { session: (args: { session: { user: Record<string, unknown> }; token: Record<string, unknown> }) => { user: { id?: string } } }
    }

    const session = callbacks.session({ session: { user: {} }, token: { sub: '7', accessToken: 'jwt', role: 'user' } })

    expect(session.user.id).toBe('7')
  })

  it.each([
    ['expired backend token', { exp: 1999 }],
    ['backend token at its expiry', { exp: 2000 }],
    ['backend token without an expiry', {}],
    ['backend token with a non-numeric expiry', { exp: '3000' }],
    ['malformed backend token', null],
  ])('ends the session for an %s even when its cookie has not expired', async (_label, payload) => {
    vi.spyOn(Date, 'now').mockReturnValue(2_000_000)
    await import('@/lib/auth')
    const { callbacks } = (nextAuthMock.mock.calls[0] as unknown[])[0] as {
      callbacks: { jwt: (args: { token: Record<string, unknown> }) => Record<string, unknown> | null }
    }
    const accessToken = payload === null
      ? 'not-a-jwt'
      : `e30.${Buffer.from(JSON.stringify(payload)).toString('base64url')}.signature`
    const token = { sub: '7', accessToken, exp: 2000 + 30 * 24 * 60 * 60 }

    expect(callbacks.jwt({ token })).toBeNull()
  })

  it('keeps a fresh backend token and role when the user signs in again', async () => {
    vi.spyOn(Date, 'now').mockReturnValue(2_000_000)
    await import('@/lib/auth')
    const { callbacks } = (nextAuthMock.mock.calls[0] as unknown[])[0] as {
      callbacks: { jwt: (args: { token: Record<string, unknown>; user: Record<string, unknown> }) => Record<string, unknown> | null }
    }
    const accessToken = `e30.${Buffer.from(JSON.stringify({ exp: 3000 })).toString('base64url')}.signature`

    expect(callbacks.jwt({ token: { sub: '7' }, user: { accessToken, role: 'user' } })).toEqual({
      sub: '7',
      accessToken,
      role: 'user',
    })
  })
})

describe('credentials sign-in', () => {
  type Authorize = (credentials: Record<string, string>, request: Request) => Promise<unknown>
  const fetchMock = vi.fn()
  const request = new Request('http://app.test/api/auth/callback/credentials', {
    headers: { 'x-forwarded-for': '203.0.113.7' },
  })

  async function loadAuthorize(): Promise<Authorize> {
    await import('@/lib/auth')
    const { providers } = (nextAuthMock.mock.calls[0] as unknown[])[0] as { providers: { authorize: Authorize }[] }
    return providers[0].authorize
  }

  beforeEach(() => {
    vi.resetModules()
    nextAuthMock.mockClear()
    fetchMock.mockReset()
    vi.stubGlobal('fetch', fetchMock)
  })

  afterEach(() => vi.unstubAllGlobals())

  it('passes the address of the client to the backend', async () => {
    fetchMock.mockResolvedValue(new Response(null, { status: 401 }))
    const authorize = await loadAuthorize()

    await expect(authorize({ email: 'a@b.eu', password: 'x' }, request)).resolves.toBeNull()

    expect(fetchMock.mock.calls[0][1].headers).toMatchObject({ 'X-Forwarded-For': '203.0.113.7' })
  })

  it.each([
    [429, 'rate_limited'],
    [500, 'unavailable'],
    [503, 'unavailable'],
  ])('reports a %i from the backend as %s, not as wrong credentials', async (status, code) => {
    fetchMock.mockResolvedValue(new Response(null, { status }))
    const authorize = await loadAuthorize()

    await expect(authorize({ email: 'a@b.eu', password: 'x' }, request)).rejects.toMatchObject({ code })
  })

  it('reports an unreachable backend as unavailable', async () => {
    fetchMock.mockRejectedValue(new TypeError('fetch failed'))
    const authorize = await loadAuthorize()

    await expect(authorize({ email: 'a@b.eu', password: 'x' }, request)).rejects.toMatchObject({ code: 'unavailable' })
  })
})
