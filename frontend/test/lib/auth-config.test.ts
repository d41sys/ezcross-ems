import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const { nextAuthMock } = vi.hoisted(() => ({
  nextAuthMock: vi.fn(() => ({
    auth: vi.fn(),
    handlers: {},
    signIn: vi.fn(),
    signOut: vi.fn(),
  })),
}))

vi.mock('next-auth', () => ({ default: nextAuthMock }))
vi.mock('next-auth/providers/credentials', () => ({
  default: vi.fn((config: unknown) => config),
}))
vi.mock('@/lib/api-url', () => ({
  buildApiUrl: vi.fn(),
  getServerApiBaseUrl: vi.fn(() => 'http://127.0.0.1:8000/api/v1'),
}))

describe('Auth.js session cookie configuration', () => {
  beforeEach(() => {
    vi.resetModules()
    nextAuthMock.mockClear()
  })

  afterEach(() => {
    vi.unstubAllEnvs()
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
})
