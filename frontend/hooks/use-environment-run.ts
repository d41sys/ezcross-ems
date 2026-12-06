'use client'

import { useCallback, useEffect, useMemo, useRef, useState } from 'react'

import { getEnvironmentRun } from '@/lib/api'

export type RunStatus =
  | 'IDLE'
  | 'QUEUED'
  | 'PENDING'
  | 'RUNNING'
  | 'COMPLETED'
  | 'FAILED'
  | 'CANCELLED'

export interface EnvironmentRunState {
  runId: number | null
  status: RunStatus
  /** 0-100 estimated percent complete based on status transitions */
  percent: number
  error: string | null
}

const POLL_INTERVAL_MS = 2000
const MAX_POLL_ATTEMPTS = 90 // stop after 3 minutes of polling
const TERMINAL_STATUSES = new Set<RunStatus>(['COMPLETED', 'FAILED', 'CANCELLED'])

function isValidPositiveId(value: number | null | undefined): value is number {
  return typeof value === 'number' && Number.isSafeInteger(value) && value > 0
}

function hasValidToken(token: string | null | undefined): token is string {
  return typeof token === 'string' && token.trim().length > 0
}

function normalizeRunStatus(raw: unknown): Exclude<RunStatus, 'IDLE'> | null {
  if (typeof raw !== 'string') return null
  switch (raw.trim().toUpperCase()) {
    case 'QUEUED':
      return 'QUEUED'
    case 'PENDING':
      return 'PENDING'
    case 'RUNNING':
      return 'RUNNING'
    case 'COMPLETED':
      return 'COMPLETED'
    case 'FAILED':
      return 'FAILED'
    case 'CANCELLED':
    case 'CANCELED':
      return 'CANCELLED'
    default:
      return null
  }
}

function statusToPercent(status: RunStatus): number {
  switch (status) {
    case 'QUEUED':
    case 'PENDING':
      return 10
    case 'RUNNING':
      return 50
    case 'COMPLETED':
      return 100
    case 'IDLE':
    case 'FAILED':
    case 'CANCELLED':
      return 0
    default: {
      const _exhaustive: never = status
      return _exhaustive
    }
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

  const mountedRef = useRef(true)
  const generationRef = useRef(0)
  const activeRunIdRef = useRef<number | null>(null)
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const pollCountRef = useRef(0)
  const pollRef = useRef<((id: number, generation: number) => Promise<void>) | null>(null)

  const clearTimer = useCallback(() => {
    if (timerRef.current !== null) {
      clearTimeout(timerRef.current)
      timerRef.current = null
    }
  }, [])

  const scheduleNextPoll = useCallback(
    (id: number, generation: number) => {
      clearTimer()
      if (!mountedRef.current || generationRef.current !== generation || activeRunIdRef.current !== id) {
        return
      }
      timerRef.current = setTimeout(() => {
        timerRef.current = null
        if (!mountedRef.current || generationRef.current !== generation || activeRunIdRef.current !== id) {
          return
        }
        void pollRef.current?.(id, generation)
      }, POLL_INTERVAL_MS)
    },
    [clearTimer],
  )

  const poll = useCallback(
    async (id: number, generation: number) => {
      if (
        !mountedRef.current ||
        generationRef.current !== generation ||
        activeRunIdRef.current !== id ||
        !hasValidToken(token) ||
        !isValidPositiveId(envId) ||
        !isValidPositiveId(id)
      ) {
        return
      }

      clearTimer()
      pollCountRef.current += 1
      if (pollCountRef.current > MAX_POLL_ATTEMPTS) {
        setState((prev) => ({
          ...prev,
          status: 'FAILED',
          percent: 0,
          error: 'Simulation timed out.',
        }))
        return
      }

      try {
        const run = await getEnvironmentRun(token, envId, id)
        if (!mountedRef.current || generationRef.current !== generation || activeRunIdRef.current !== id) {
          return
        }

        const normalizedStatus =
          run !== null && typeof run === 'object' ? normalizeRunStatus(run.status) : null
        if (normalizedStatus === null) {
          setState((prev) => ({ ...prev, error: 'Failed to fetch run status' }))
          scheduleNextPoll(id, generation)
          return
        }

        const normalizedError =
          typeof run.error_message === 'string' && run.error_message.length > 0
            ? run.error_message
            : null

        setState({
          runId: id,
          status: normalizedStatus,
          percent: statusToPercent(normalizedStatus),
          error: normalizedError,
        })

        if (!TERMINAL_STATUSES.has(normalizedStatus)) {
          scheduleNextPoll(id, generation)
        }
      } catch {
        if (!mountedRef.current || generationRef.current !== generation || activeRunIdRef.current !== id) {
          return
        }
        setState((prev) => ({ ...prev, error: 'Failed to fetch run status' }))
        scheduleNextPoll(id, generation)
      }
    },
    [token, envId, clearTimer, scheduleNextPoll],
  )

  useEffect(() => {
    pollRef.current = poll
  }, [poll])

  useEffect(() => {
    mountedRef.current = true
    return () => {
      mountedRef.current = false
      generationRef.current += 1
      activeRunIdRef.current = null
      clearTimer()
    }
  }, [clearTimer])

  const startPolling = useCallback(
    (id: number) => {
      clearTimer()
      const nextGeneration = generationRef.current + 1
      generationRef.current = nextGeneration

      if (!isValidPositiveId(id) || !hasValidToken(token) || !isValidPositiveId(envId)) {
        activeRunIdRef.current = null
        pollCountRef.current = 0
        return
      }

      activeRunIdRef.current = id
      pollCountRef.current = 0
      setState({ runId: id, status: 'QUEUED', percent: 10, error: null })
      void poll(id, nextGeneration)
    },
    [clearTimer, envId, poll, token],
  )

  const stopPolling = useCallback(() => {
    generationRef.current += 1
    clearTimer()
    activeRunIdRef.current = null
    pollCountRef.current = 0
    setState({ runId: null, status: 'IDLE', percent: 0, error: null })
  }, [clearTimer])

  // Start polling automatically when runId prop changes
  useEffect(() => {
    let cancelled = false
    if (isValidPositiveId(runId) && hasValidToken(token) && isValidPositiveId(envId)) {
      void Promise.resolve().then(() => {
        if (!cancelled && mountedRef.current) {
          startPolling(runId)
        }
      })
    } else {
      generationRef.current += 1
      activeRunIdRef.current = null
      clearTimer()
    }
    return () => {
      cancelled = true
      generationRef.current += 1
      activeRunIdRef.current = null
      clearTimer()
    }
  }, [runId, token, envId, startPolling, clearTimer])

  return useMemo(
    () => ({ ...state, startPolling, stopPolling }),
    [state, startPolling, stopPolling],
  )
}
