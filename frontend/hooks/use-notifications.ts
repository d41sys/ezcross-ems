'use client'

import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useSession } from 'next-auth/react'
import {
  getNotifications,
  getUnreadNotificationCount,
  markAllNotificationsRead,
  markNotificationRead,
  type Notification,
} from '@/lib/api'

export type { Notification } from '@/lib/api'

const POLL_INTERVAL_MS = 30_000
const EMPTY_NOTIFICATIONS: Notification[] = []

function isValidNotificationId(value: unknown): value is number {
  return typeof value === 'number' && Number.isSafeInteger(value) && value > 0
}

function isNotificationItem(value: unknown): value is Notification {
  if (value === null || typeof value !== 'object') return false
  if (!('id' in value) || !('title' in value) || !('read' in value)) return false
  return (
    isValidNotificationId(value.id) &&
    typeof value.title === 'string' &&
    typeof value.read === 'boolean'
  )
}

function parseUnreadCount(value: unknown): number | null {
  if (value === null || typeof value !== 'object' || !('count' in value)) return null
  const { count } = value
  if (typeof count !== 'number' || !Number.isFinite(count) || count < 0) return null
  return Math.floor(count)
}

function getErrorMessage(error: unknown): string {
  if (error instanceof Error && error.message.trim().length > 0) {
    return error.message
  }
  return 'Unable to load notifications'
}

export function useNotifications() {
  const sessionResult = useSession()
  const rawToken = sessionResult?.data?.user?.accessToken
  const token = typeof rawToken === 'string' ? rawToken.trim() : ''

  const [notifications, setNotifications] = useState<Notification[]>([])
  const [unreadCount, setUnreadCount] = useState(0)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const mountedRef = useRef(true)
  const sessionGenRef = useRef(0)
  const listEpochRef = useRef(0)
  const unreadEpochRef = useRef(0)
  const notificationsRef = useRef<Notification[]>([])
  const pendingReadIdsRef = useRef<Set<number>>(new Set())
  const markingAllRef = useRef(false)
  const unreadPollInFlightRef = useRef(false)
  const intervalRef = useRef<ReturnType<typeof setInterval> | null>(null)

  const fetchNotifications = useCallback(async () => {
    if (!token) return
    const sessionGen = sessionGenRef.current
    const listReq = ++listEpochRef.current
    const unreadReq = ++unreadEpochRef.current

    try {
      const raw: unknown = await getNotifications(token, { limit: 20 })
      if (!mountedRef.current || sessionGenRef.current !== sessionGen) return
      if (listEpochRef.current !== listReq) return

      if (!Array.isArray(raw)) {
        setError('Unable to load notifications')
        return
      }

      const validNotifications = raw.filter(isNotificationItem)
      notificationsRef.current = validNotifications
      setNotifications(validNotifications)
      if (unreadEpochRef.current === unreadReq) {
        setUnreadCount(validNotifications.filter((n) => !n.read).length)
      }
      setError(null)
    } catch (err) {
      if (!mountedRef.current || sessionGenRef.current !== sessionGen) return
      if (listEpochRef.current !== listReq) return
      setError(getErrorMessage(err))
    }
  }, [token])

  const fetchUnreadCount = useCallback(async () => {
    if (!token) return
    const sessionGen = sessionGenRef.current
    const unreadReq = ++unreadEpochRef.current

    try {
      const raw: unknown = await getUnreadNotificationCount(token)
      if (!mountedRef.current || sessionGenRef.current !== sessionGen) return
      if (unreadEpochRef.current !== unreadReq) return

      const count = parseUnreadCount(raw)
      if (count === null) {
        setError('Unable to load notifications')
        return
      }

      setUnreadCount(count)
      setError(null)
    } catch (err) {
      if (!mountedRef.current || sessionGenRef.current !== sessionGen) return
      if (unreadEpochRef.current !== unreadReq) return
      setError(getErrorMessage(err))
    }
  }, [token])

  const markAsRead = useCallback(
    async (notificationId: number) => {
      if (!token || !isValidNotificationId(notificationId)) return
      if (pendingReadIdsRef.current.has(notificationId)) return

      const sessionGen = sessionGenRef.current
      pendingReadIdsRef.current.add(notificationId)

      try {
        await markNotificationRead(token, notificationId)
        if (!mountedRef.current || sessionGenRef.current !== sessionGen) return

        listEpochRef.current += 1
        unreadEpochRef.current += 1

        const existing = notificationsRef.current.find((n) => n.id === notificationId)
        const shouldDecrement = existing ? !existing.read : true
        const nextNotifications = notificationsRef.current.map((n) =>
          n.id === notificationId ? { ...n, read: true } : n,
        )
        notificationsRef.current = nextNotifications
        setNotifications(nextNotifications)
        if (shouldDecrement) {
          setUnreadCount((prev) => Math.max(0, prev - 1))
        }
        setError(null)
      } catch (err) {
        if (!mountedRef.current || sessionGenRef.current !== sessionGen) return
        setError(getErrorMessage(err))
      } finally {
        if (sessionGenRef.current === sessionGen) {
          pendingReadIdsRef.current.delete(notificationId)
        }
      }
    },
    [token],
  )

  const markAllRead = useCallback(async () => {
    if (!token || markingAllRef.current) return

    const sessionGen = sessionGenRef.current
    markingAllRef.current = true

    try {
      await markAllNotificationsRead(token)
      if (!mountedRef.current || sessionGenRef.current !== sessionGen) return

      listEpochRef.current += 1
      unreadEpochRef.current += 1

      const nextNotifications = notificationsRef.current.map((n) => ({ ...n, read: true }))
      notificationsRef.current = nextNotifications
      setNotifications(nextNotifications)
      setUnreadCount(0)
      setError(null)
    } catch (err) {
      if (!mountedRef.current || sessionGenRef.current !== sessionGen) return
      setError(getErrorMessage(err))
    } finally {
      if (sessionGenRef.current === sessionGen) {
        markingAllRef.current = false
      }
    }
  }, [token])

  useEffect(() => {
    mountedRef.current = true
    const pendingReadIds = pendingReadIdsRef.current
    return () => {
      mountedRef.current = false
      sessionGenRef.current += 1
      pendingReadIds.clear()
      markingAllRef.current = false
      unreadPollInFlightRef.current = false
      if (intervalRef.current !== null) {
        clearInterval(intervalRef.current)
        intervalRef.current = null
      }
    }
  }, [])

  // Initial load and session change reset
  useEffect(() => {
    sessionGenRef.current += 1
    pendingReadIdsRef.current.clear()
    markingAllRef.current = false
    unreadPollInFlightRef.current = false

    let active = true
    if (!token) {
      notificationsRef.current = []
      void Promise.resolve().then(() => {
        if (!active || !mountedRef.current) return
        setNotifications([])
        setUnreadCount(0)
        setLoading(false)
        setError(null)
      })
      return () => {
        active = false
        sessionGenRef.current += 1
      }
    }

    const loadNotifications = async () => {
      notificationsRef.current = []
      setNotifications([])
      setUnreadCount(0)
      setError(null)
      setLoading(true)
      await fetchNotifications()
      if (active && mountedRef.current) {
        setLoading(false)
      }
    }
    void loadNotifications()

    return () => {
      active = false
      sessionGenRef.current += 1
    }
  }, [token, fetchNotifications])

  // Poll for unread count and sync on tab visibility recovery
  useEffect(() => {
    if (!token) return

    const pollUnread = () => {
      if (typeof document !== 'undefined' && document.visibilityState === 'hidden') return
      if (unreadPollInFlightRef.current) return
      const pollSessionGen = sessionGenRef.current
      unreadPollInFlightRef.current = true
      void fetchUnreadCount().finally(() => {
        if (sessionGenRef.current === pollSessionGen) {
          unreadPollInFlightRef.current = false
        }
      })
    }

    intervalRef.current = setInterval(pollUnread, POLL_INTERVAL_MS)

    const handleVisibilityChange = () => {
      if (typeof document !== 'undefined' && document.visibilityState === 'visible') {
        pollUnread()
      }
    }

    const hasDocumentListeners =
      typeof document !== 'undefined' &&
      typeof document.addEventListener === 'function' &&
      typeof document.removeEventListener === 'function'

    if (hasDocumentListeners) {
      document.addEventListener('visibilitychange', handleVisibilityChange)
    }

    return () => {
      if (intervalRef.current !== null) {
        clearInterval(intervalRef.current)
        intervalRef.current = null
      }
      if (hasDocumentListeners) {
        document.removeEventListener('visibilitychange', handleVisibilityChange)
      }
    }
  }, [token, fetchUnreadCount])

  const visibleNotifications = token ? notifications : EMPTY_NOTIFICATIONS
  const visibleUnreadCount = token ? unreadCount : 0
  const visibleLoading = token ? loading : false
  const visibleError = token ? error : null

  return useMemo(
    () => ({
      notifications: visibleNotifications,
      unreadCount: visibleUnreadCount,
      loading: visibleLoading,
      error: visibleError,
      markAsRead,
      markAllRead,
      refresh: fetchNotifications,
    }),
    [
      visibleNotifications,
      visibleUnreadCount,
      visibleLoading,
      visibleError,
      markAsRead,
      markAllRead,
      fetchNotifications,
    ],
  )
}
