import { renderHook, act, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import type { Notification } from '@/lib/api'

vi.mock('next-auth/react', () => ({
  useSession: vi.fn(),
}))

vi.mock('@/lib/api', () => ({
  getNotifications: vi.fn(),
  getUnreadNotificationCount: vi.fn(),
  markAllNotificationsRead: vi.fn(),
  markNotificationRead: vi.fn(),
}))

import { useSession } from 'next-auth/react'
import * as api from '@/lib/api'
import { useNotifications } from '@/hooks/use-notifications'

function makeNotification(
  id: number,
  overrides: Partial<Notification> = {},
): Notification {
  return {
    id,
    user_id: 1,
    workspace_id: null,
    type: 'experiment',
    title: `Notification ${id}`,
    body: null,
    metadata: {},
    read: false,
    created_at: '2026-07-07T10:00:00Z',
    ...overrides,
  }
}

describe('useNotifications', () => {
  beforeEach(() => {
    vi.mocked(useSession).mockReturnValue({
      data: { user: { accessToken: 'token' } },
      status: 'authenticated',
      update: vi.fn(),
    } as unknown as ReturnType<typeof useSession>)
  })

  afterEach(() => {
    vi.useRealTimers()
    vi.clearAllMocks()
  })

  it('loads notifications for the signed-in user and derives unread count', async () => {
    vi.mocked(api.getNotifications).mockResolvedValue([
      makeNotification(1),
      makeNotification(2, { read: true }),
    ])

    const { result, unmount } = renderHook(() => useNotifications())

    await waitFor(() => expect(result.current.notifications).toHaveLength(2))

    expect(api.getNotifications).toHaveBeenCalledWith('token', { limit: 20 })
    expect(result.current.unreadCount).toBe(1)
    expect(result.current.error).toBeNull()

    unmount()
  })

  it('marks one notification as read after the API call succeeds', async () => {
    vi.mocked(api.getNotifications).mockResolvedValue([makeNotification(1)])
    vi.mocked(api.markNotificationRead).mockResolvedValue(
      makeNotification(1, { read: true }),
    )

    const { result, unmount } = renderHook(() => useNotifications())
    await waitFor(() => expect(result.current.notifications).toHaveLength(1))

    await act(async () => {
      await result.current.markAsRead(1)
    })

    expect(api.markNotificationRead).toHaveBeenCalledWith('token', 1)
    expect(result.current.notifications[0]?.read).toBe(true)
    expect(result.current.unreadCount).toBe(0)

    unmount()
  })

  it('polls unread count on the notification interval', async () => {
    vi.useFakeTimers()
    vi.mocked(api.getNotifications).mockResolvedValue([])
    vi.mocked(api.getUnreadNotificationCount).mockResolvedValue({ count: 4 })

    const { result, unmount } = renderHook(() => useNotifications())

    await act(async () => {})
    expect(api.getUnreadNotificationCount).not.toHaveBeenCalled()

    await act(async () => {
      await vi.advanceTimersByTimeAsync(30_000)
    })

    expect(api.getUnreadNotificationCount).toHaveBeenCalledWith('token')
    expect(result.current.unreadCount).toBe(4)

    unmount()
  })

  it('marks all notifications read after the API call succeeds', async () => {
    vi.mocked(api.getNotifications).mockResolvedValue([
      makeNotification(1),
      makeNotification(2),
    ])
    vi.mocked(api.markAllNotificationsRead).mockResolvedValue()

    const { result, unmount } = renderHook(() => useNotifications())
    await waitFor(() => expect(result.current.notifications).toHaveLength(2))

    await act(async () => {
      await result.current.markAllRead()
    })

    expect(api.markAllNotificationsRead).toHaveBeenCalledWith('token')
    expect(result.current.notifications.every(n => n.read)).toBe(true)
    expect(result.current.unreadCount).toBe(0)

    unmount()
  })

  it('exposes API failures as hook error state', async () => {
    vi.mocked(api.getNotifications).mockRejectedValue(new Error('offline'))

    const { result, unmount } = renderHook(() => useNotifications())

    await waitFor(() => expect(result.current.error).toBe('offline'))

    expect(result.current.loading).toBe(false)

    unmount()
  })
})
