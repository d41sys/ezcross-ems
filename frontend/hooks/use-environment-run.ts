'use client'

import { useCallback, useEffect, useRef, useState } from 'react'

import { getEnvironmentRun, type EnvironmentRun } from '@/lib/api'

type RunStatus = 'IDLE' | 'QUEUED' | 'PENDING' | 'RUNNING' | 'COMPLETED' | 'FAILED'

export interface EnvironmentRunState {
  runId: number | null
  status: RunStatus
  /** 0-100 estimated percent complete based on status transitions */
  percent: number
  error: string | null
}

const POLL_INTERVAL_MS = 2000
const MAX_POLL_ATTEMPTS = 90 // stop after 3 minutes of polling
const TERMINAL_STATUSES = new Set<EnvironmentRun['status']>(['COMPLETED', 'FAILED'])

function statusToPercent(status: EnvironmentRun['status']): number {
  switch (status) {
    case 'QUEUED': return 10
    case 'PENDING': return 10
    case 'RUNNING': return 50
    case 'COMPLETED': return 100
    case 'FAILED': return 0
    default: return 0
  }
}

/**
 * Poll a backend environment run until it reaches a terminal state.
 *
 * @param token   JWT bearer token — pass `null` to skip polling.
 * @param envId   Environment id.
 * @param runId   Run id to poll, or `null` to not start polling.
 */
export function useEnvironmentRun(
  token: string | null,
  envId: number | null,
  runId: number | null,
): EnvironmentRunState & { startPolling: (id: number) => void; stopPolling: () => void } {
  const [state, setState] = useState<EnvironmentRunState>({
    runId: null,
    status: 'IDLE',
    percent: 0,
    error: null,
  })

  const activeRunIdRef = useRef<number | null>(null)
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const stoppedRef = useRef(false)
  const pollCountRef = useRef(0)
  const pollRef = useRef<((id: number) => Promise<void>) | null>(null)

  const clearTimer = useCallback(() => {
    if (timerRef.current !== null) {
      clearTimeout(timerRef.current)
      timerRef.current = null
    }
  }, [])

  const poll = useCallback(
    async (id: number) => {
      if (!token || !envId || stoppedRef.current) return
      pollCountRef.current += 1
      if (pollCountRef.current > MAX_POLL_ATTEMPTS) {
        setState((prev) => ({ ...prev, status: 'FAILED', error: 'Simulation timed out.' }))
        return
      }
      try {
        const run = await getEnvironmentRun(token, envId, id)
        if (stoppedRef.current || activeRunIdRef.current !== id) return
        setState({
          runId: id,
          status: run.status,
          percent: statusToPercent(run.status),
          error: run.error_message,
        })
        if (!TERMINAL_STATUSES.has(run.status)) {
          timerRef.current = setTimeout(() => void pollRef.current?.(id), POLL_INTERVAL_MS)
        }
      } catch {
        if (stoppedRef.current || activeRunIdRef.current !== id) return
        setState((prev) => ({ ...prev, error: 'Failed to fetch run status' }))
        timerRef.current = setTimeout(() => void pollRef.current?.(id), POLL_INTERVAL_MS)
      }
    },
    [token, envId],
  )
  useEffect(() => {
    pollRef.current = poll
  }, [poll])

  const startPolling = useCallback(
    (id: number) => {
      clearTimer()
      stoppedRef.current = false
      activeRunIdRef.current = id
      pollCountRef.current = 0
      setState({ runId: id, status: 'QUEUED', percent: 10, error: null })
      void poll(id)
    },
    [clearTimer, poll],
  )

  const stopPolling = useCallback(() => {
    stoppedRef.current = true
    clearTimer()
    activeRunIdRef.current = null
    setState({ runId: null, status: 'IDLE', percent: 0, error: null })
  }, [clearTimer])

  // Start polling automatically when runId prop changes
  useEffect(() => {
    let cancelled = false
    if (runId !== null && token && envId) {
      void Promise.resolve().then(() => {
        if (!cancelled) {
          startPolling(runId)
        }
      })
    }
    return () => {
      cancelled = true
      clearTimer()
    }
  }, [runId, token, envId, startPolling, clearTimer])

  return { ...state, startPolling, stopPolling }
}
