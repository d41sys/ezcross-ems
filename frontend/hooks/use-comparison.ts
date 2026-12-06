'use client'

import { useCallback, useEffect, useRef, useState } from 'react'

import {
  getComparison,
  getComparisonDispatch,
  getComparisons,
  type ComparisonDispatch,
  type ComparisonSummary,
} from '@/lib/api'

const TERMINAL_STATUSES: ComparisonSummary['status'][] = ['COMPLETED', 'FAILED']
const POLL_INTERVAL_MS = 3000

interface ComparisonsState {
  key: string | null
  comparisons: ComparisonSummary[]
  loading: boolean
  error: string | null
}

interface ComparisonStatusState {
  key: string | null
  comparison: ComparisonSummary | null
  error: string | null
}

interface ComparisonDispatchState {
  key: string | null
  dispatch: ComparisonDispatch | null
  loading: boolean
  error: string | null
}

export function useComparisons(buildingId: number | null, token: string) {
  const [state, setState] = useState<ComparisonsState>({
    key: null,
    comparisons: [],
    loading: false,
    error: null,
  })
  const requestIdRef = useRef(0)
  const mountedRef = useRef(true)

  const isEnabled = Boolean(buildingId && token)
  const requestKey = isEnabled ? `${buildingId}:${token}` : null

  useEffect(() => {
    mountedRef.current = true
    return () => {
      mountedRef.current = false
    }
  }, [])

  const refetch = useCallback(async () => {
    const requestId = ++requestIdRef.current
    if (!buildingId || !token) {
      if (mountedRef.current) {
        setState({ key: null, comparisons: [], loading: false, error: null })
      }
      return
    }
    const key = `${buildingId}:${token}`
    setState(prev => ({
      key,
      comparisons: prev.key === key ? prev.comparisons : [],
      loading: true,
      error: null,
    }))
    try {
      const data = await getComparisons(token, buildingId)
      if (!mountedRef.current || requestIdRef.current !== requestId) return
      setState({ key, comparisons: data, loading: false, error: null })
    } catch (err) {
      if (!mountedRef.current || requestIdRef.current !== requestId) return
      setState(prev => ({
        key,
        comparisons: prev.key === key ? prev.comparisons : [],
        loading: false,
        error: err instanceof Error ? err.message : 'Failed to load comparisons',
      }))
    }
  }, [buildingId, token])

  useEffect(() => {
    if (!buildingId || !token) {
      requestIdRef.current += 1
      return
    }
    const key = `${buildingId}:${token}`
    const requestId = ++requestIdRef.current

    const load = async () => {
      setState(prev => ({
        key,
        comparisons: prev.key === key ? prev.comparisons : [],
        loading: true,
        error: null,
      }))
      try {
        const data = await getComparisons(token, buildingId)
        if (!mountedRef.current || requestIdRef.current !== requestId) return
        setState({ key, comparisons: data, loading: false, error: null })
      } catch (err) {
        if (!mountedRef.current || requestIdRef.current !== requestId) return
        setState(prev => ({
          key,
          comparisons: prev.key === key ? prev.comparisons : [],
          loading: false,
          error: err instanceof Error ? err.message : 'Failed to load comparisons',
        }))
      }
    }

    void load()
    return () => {
      requestIdRef.current += 1
    }
  }, [buildingId, token])

  const isCurrent = requestKey !== null && state.key === requestKey
  return {
    comparisons: isCurrent ? state.comparisons : [],
    loading: isCurrent ? state.loading : false,
    error: isCurrent ? state.error : null,
    refetch,
  }
}

export function useComparisonStatus(comparisonId: number | null, token: string) {
  const [state, setState] = useState<ComparisonStatusState>({
    key: null,
    comparison: null,
    error: null,
  })
  const timeoutRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const isEnabled = comparisonId !== null && token.length > 0
  const requestKey = isEnabled ? `${comparisonId}:${token}` : null

  useEffect(() => {
    if (!isEnabled || comparisonId === null) return

    const key = `${comparisonId}:${token}`
    let cancelled = false

    const clearScheduledPoll = () => {
      if (timeoutRef.current !== null) {
        clearTimeout(timeoutRef.current)
        timeoutRef.current = null
      }
    }

    const scheduleNextPoll = () => {
      if (cancelled) return
      clearScheduledPoll()
      timeoutRef.current = setTimeout(() => {
        timeoutRef.current = null
        void poll()
      }, POLL_INTERVAL_MS)
    }

    const poll = async () => {
      try {
        const next = await getComparison(token, comparisonId)
        if (cancelled) return
        setState({ key, comparison: next, error: null })
        if (!TERMINAL_STATUSES.includes(next.status)) {
          scheduleNextPoll()
        }
      } catch (err) {
        if (cancelled) return
        setState(prev => ({
          key,
          comparison: prev.key === key ? prev.comparison : null,
          error: err instanceof Error ? err.message : 'Failed to load comparison',
        }))
        scheduleNextPoll()
      }
    }

    void poll()

    return () => {
      cancelled = true
      clearScheduledPoll()
    }
  }, [comparisonId, isEnabled, token])

  const isCurrent = requestKey !== null && state.key === requestKey
  return {
    comparison: isCurrent ? state.comparison : null,
    error: isCurrent ? state.error : null,
  }
}

export function useComparisonDispatch(comparisonId: number | null, token: string, enabled: boolean) {
  const [state, setState] = useState<ComparisonDispatchState>({
    key: null,
    dispatch: null,
    loading: false,
    error: null,
  })
  const isEnabled = Boolean(comparisonId && token && enabled)
  const requestKey = isEnabled ? `${comparisonId}:${token}` : null

  useEffect(() => {
    if (!comparisonId || !token || !enabled) {
      return
    }

    const key = `${comparisonId}:${token}`
    let cancelled = false

    const load = async () => {
      setState(prev => ({
        key,
        dispatch: prev.key === key ? prev.dispatch : null,
        loading: true,
        error: null,
      }))
      try {
        const next = await getComparisonDispatch(token, comparisonId)
        if (!cancelled) {
          setState({ key, dispatch: next, loading: false, error: null })
        }
      } catch (err) {
        if (!cancelled) {
          setState(prev => ({
            key,
            dispatch: prev.key === key ? prev.dispatch : null,
            loading: false,
            error: err instanceof Error ? err.message : 'Failed to load dispatch',
          }))
        }
      }
    }

    void load()
    return () => {
      cancelled = true
    }
  }, [comparisonId, token, enabled])

  const isCurrent = requestKey !== null && state.key === requestKey
  return {
    dispatch: isCurrent ? state.dispatch : null,
    loading: isCurrent ? state.loading : false,
    error: isCurrent ? state.error : null,
  }
}
