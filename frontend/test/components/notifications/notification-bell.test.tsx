import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import { NotificationBell } from '@/components/notifications/notification-bell'
import { TooltipProvider } from '@/components/ui'
import { useNotifications, type Notification } from '@/hooks/use-notifications'

const markAsRead = vi.fn()
const markAllRead = vi.fn()

function makeNotification(overrides: Partial<Notification> = {}): Notification {
  return {
    id: 1,
    user_id: 1,
    workspace_id: 7,
    type: 'experiment.completed',
    title: 'Forecast complete',
    body: 'Tomorrow load forecast is ready.',
    metadata: {},
    read: false,
    created_at: new Date(Date.now() - 90_000).toISOString(),
    ...overrides,
  }
}

vi.mock('@/hooks/use-notifications', () => ({
  useNotifications: vi.fn(() => ({
    notifications: [makeNotification()],
    unreadCount: 1,
    loading: false,
    error: null,
    markAsRead,
    markAllRead,
    refresh: vi.fn(),
  })),
}))

describe('NotificationBell', () => {
  it('shows unread count and marks one notification read from the menu', async () => {
    render(<NotificationBell />, { wrapper: TooltipProvider })

    expect(screen.getByRole('button', { name: /notifications, 1 unread/i })).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: /notifications,/i }))
    fireEvent.click(await screen.findByRole('button', { name: /^forecast complete/i }))

    expect(markAsRead).toHaveBeenCalledWith(1)
  })

  it('marks all notifications read with an explicit action', async () => {
    render(<NotificationBell />, { wrapper: TooltipProvider })

    fireEvent.click(screen.getByRole('button', { name: /notifications,/i }))
    fireEvent.click(await screen.findByRole('button', { name: /mark all read/i }))

    expect(markAllRead).toHaveBeenCalledTimes(1)
  })

  it('filters to unread items and links to the notification target', async () => {
    vi.mocked(useNotifications).mockReturnValue({
      notifications: [
        makeNotification({ metadata: { href: '/experiments/9/results' } }),
        makeNotification({ id: 2, title: 'Dataset imported', read: true }),
      ],
      unreadCount: 1,
      loading: false,
      error: null,
      markAsRead,
      markAllRead,
      refresh: vi.fn(),
    })
    render(<NotificationBell />, { wrapper: TooltipProvider })

    fireEvent.click(screen.getByRole('button', { name: /notifications,/i }))
    expect(await screen.findByRole('button', { name: /dataset imported/i })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /open "forecast complete"/i })).toHaveAttribute(
      'href',
      '/experiments/9/results',
    )

    fireEvent.click(screen.getByRole('radio', { name: /unread/i }))

    expect(screen.queryByRole('button', { name: /dataset imported/i })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: /forecast complete, unread/i })).toBeInTheDocument()
  })
})
