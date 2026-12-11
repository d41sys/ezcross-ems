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

function clampNotificationLimit(limit: unknown): number | null {
  if (typeof limit !== 'number' || !Number.isFinite(limit)) return null
  return Math.min(100, Math.max(1, Math.trunc(limit)))
}

function encodePositiveIntId(value: number, name: string): string {
  if (typeof value !== 'number' || !Number.isSafeInteger(value) || value <= 0) {
    throw new RangeError(`${name} must be a positive integer`)
  }
  return encodeURIComponent(String(value))
}

function buildNotificationListPath(options: NotificationListOptions): string {
  const params = new URLSearchParams()
  if (options?.limit !== undefined) {
    const clamped = clampNotificationLimit(options.limit)
    if (clamped !== null) {
      params.set('limit', String(clamped))
    }
  }
  if (typeof options?.unreadOnly === 'boolean') {
    params.set('unread_only', String(options.unreadOnly))
  }
  const query = params.toString()
  return query ? `/notifications?${query}` : '/notifications'
}

export function getNotifications(
  token: string,
  options: NotificationListOptions = {},
): Promise<Notification[]> {
  return apiFetch<Notification[]>(buildNotificationListPath(options ?? {}), {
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

export async function markNotificationRead(
  token: string,
  notificationId: number,
): Promise<Notification> {
  const encodedId = encodePositiveIntId(notificationId, 'notificationId')
  return apiFetch<Notification>(`/notifications/${encodedId}`, {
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
