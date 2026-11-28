'use client'

import { useCallback, useEffect, useRef, useState } from 'react'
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

function getErrorMessage(error: unknown): string {
  return error instanceof Error ? error.message : 'Unable to load notifications'
}

export function useNotifications() {
  const { data: session } = useSession()
  const token = session?.user?.accessToken ?? ''
  const [notifications, setNotifications] = useState<Notification[]>([])
  const [unreadCount, setUnreadCount] = useState(0)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const intervalRef = useRef<ReturnType<typeof setInterval> | null>(null)

  const fetchNotifications = useCallback(async () => {
    if (!token) return
    try {
      const data = await getNotifications(token, { limit: 20 })
      setNotifications(data)
      setUnreadCount(data.filter(n => !n.read).length)
      setError(null)
    } catch (err) {
      setError(getErrorMessage(err))
    }
  }, [token])

  const fetchUnreadCount = useCallback(async () => {
    if (!token) return
    try {
      const data = await getUnreadNotificationCount(token)
      setUnreadCount(data.count)
      setError(null)
    } catch (err) {
      setError(getErrorMessage(err))
    }
  }, [token])

  const markAsRead = useCallback(async (notificationId: number) => {
    if (!token) return
    try {
      await markNotificationRead(token, notificationId)
      setNotifications(prev =>
        prev.map(n => n.id === notificationId ? { ...n, read: true } : n),
      )
      setUnreadCount(prev => Math.max(0, prev - 1))
      setError(null)
    } catch (err) {
      setError(getErrorMessage(err))
    }
  }, [token])

  const markAllRead = useCallback(async () => {
    if (!token) return
    try {
      await markAllNotificationsRead(token)
      setNotifications(prev => prev.map(n => ({ ...n, read: true })))
      setUnreadCount(0)
      setError(null)
    } catch (err) {
      setError(getErrorMessage(err))
    }
  }, [token])

  // Initial load
  useEffect(() => {
    if (!token) return
    let active = true
    const loadNotifications = async () => {
      setLoading(true)
      await fetchNotifications()
      if (active) {
        setLoading(false)
      }
    }
    void loadNotifications()
    return () => {
      active = false
    }
  }, [token, fetchNotifications])

  // Poll for unread count
  useEffect(() => {
    if (!token) return
    intervalRef.current = setInterval(fetchUnreadCount, POLL_INTERVAL_MS)
    return () => {
      if (intervalRef.current) clearInterval(intervalRef.current)
    }
  }, [token, fetchUnreadCount])

  return {
    notifications,
    unreadCount,
    loading,
    error,
    markAsRead,
    markAllRead,
    refresh: fetchNotifications,
  }
}
