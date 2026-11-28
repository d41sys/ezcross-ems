import { afterEach, describe, expect, it, vi } from 'vitest'

import {
  getNotifications,
  getUnreadNotificationCount,
  markAllNotificationsRead,
  markNotificationRead,
} from '@/lib/api'

function makeOkResponse(body: unknown, status = 200): Response {
  return {
    ok: true,
    status,
    statusText: 'OK',
    json: () => Promise.resolve(body),
  } as unknown as Response
}

describe('notification API helpers', () => {
  afterEach(() => vi.restoreAllMocks())

  it('GETs notifications with a bounded limit and unread filter', async () => {
    const mockFetch = vi.fn().mockResolvedValue(makeOkResponse([]))
    vi.stubGlobal('fetch', mockFetch)

    await getNotifications('token', { limit: 20, unreadOnly: true })

    const [url, options] = mockFetch.mock.calls[0] as [string, RequestInit]
    expect(url).toContain('/notifications?limit=20&unread_only=true')
    expect((options.headers as Record<string, string>)['Authorization']).toBe(
      'Bearer token',
    )
  })

  it('GETs the unread notification count', async () => {
    const mockFetch = vi.fn().mockResolvedValue(makeOkResponse({ count: 3 }))
    vi.stubGlobal('fetch', mockFetch)

    const result = await getUnreadNotificationCount('token')

    const [url] = mockFetch.mock.calls[0] as [string]
    expect(url).toContain('/notifications/unread-count')
    expect(result.count).toBe(3)
  })

  it('PATCHes a notification as read', async () => {
    const mockFetch = vi.fn().mockResolvedValue(
      makeOkResponse({
        id: 8,
        user_id: 1,
        workspace_id: null,
        type: 'experiment',
        title: 'Done',
        body: null,
        metadata: {},
        read: true,
        created_at: '2026-07-07T10:00:00Z',
      }),
    )
    vi.stubGlobal('fetch', mockFetch)

    await markNotificationRead('token', 8)

    const [url, options] = mockFetch.mock.calls[0] as [string, RequestInit]
    expect(url).toContain('/notifications/8')
    expect(options.method).toBe('PATCH')
    expect(JSON.parse(options.body as string)).toEqual({ read: true })
  })

  it('POSTs mark all read', async () => {
    const mockFetch = vi.fn().mockResolvedValue({ ok: true, status: 204 } as Response)
    vi.stubGlobal('fetch', mockFetch)

    await markAllNotificationsRead('token')

    const [url, options] = mockFetch.mock.calls[0] as [string, RequestInit]
    expect(url).toContain('/notifications/mark-all-read')
    expect(options.method).toBe('POST')
  })
})
