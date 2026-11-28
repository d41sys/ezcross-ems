import { describe, expect, it } from 'vitest'
import { buildApiUrl } from '@/lib/api-url'

describe('buildApiUrl', () => {
  it('does not duplicate the API version when the base URL already includes it', () => {
    const url = buildApiUrl('/auth/login', 'http://127.0.0.1:64367/api/v1')

    expect(url).toBe('http://127.0.0.1:64367/api/v1/auth/login')
  })

  it('collapses repeated API version suffixes from the base URL', () => {
    const url = buildApiUrl(
      '/auth/register',
      'http://127.0.0.1:64367/api/v1/api/v1',
    )

    expect(url).toBe('http://127.0.0.1:64367/api/v1/auth/register')
  })

  it('does not duplicate the API version when the path already includes it', () => {
    const url = buildApiUrl(
      '/api/v1/auth/register',
      'http://127.0.0.1:64367/api/v1',
    )

    expect(url).toBe('http://127.0.0.1:64367/api/v1/auth/register')
  })
})
