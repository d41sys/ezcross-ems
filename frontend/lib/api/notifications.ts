import { apiFetch } from '@/lib/api/core'

export interface Notification {
  id: number
  user_id: number
  workspace_id: number | null
  type: string
  title: string
  body: string | null
  metadata: Record<string, unknown>
  read: boolean
  created_at: string
}

export interface NotificationListOptions {
  limit?: number
  unreadOnly?: boolean
}

export interface UnreadNotificationCount {
  count: number
}

function clampNotificationLimit(limit: number): number {
  return Math.min(100, Math.max(1, Math.trunc(limit)))
}

function buildNotificationListPath(options: NotificationListOptions): string {
  const params = new URLSearchParams()
  if (options.limit !== undefined) {
    params.set('limit', String(clampNotificationLimit(options.limit)))
  }
  if (options.unreadOnly !== undefined) {
    params.set('unread_only', String(options.unreadOnly))
  }
  const query = params.toString()
  return query ? `/notifications?${query}` : '/notifications'
}

export function getNotifications(
  token: string,
  options: NotificationListOptions = {},
): Promise<Notification[]> {
  return apiFetch<Notification[]>(buildNotificationListPath(options), {
    token,
    cache: 'no-store',
  })
}

export function getUnreadNotificationCount(
  token: string,
): Promise<UnreadNotificationCount> {
  return apiFetch<UnreadNotificationCount>('/notifications/unread-count', {
    token,
    cache: 'no-store',
  })
}

export function markNotificationRead(
  token: string,
  notificationId: number,
): Promise<Notification> {
  return apiFetch<Notification>(`/notifications/${notificationId}`, {
    method: 'PATCH',
    token,
    body: JSON.stringify({ read: true }),
  })
}

export async function markAllNotificationsRead(token: string): Promise<void> {
  await apiFetch<null>('/notifications/mark-all-read', {
    method: 'POST',
    token,
  })
}
