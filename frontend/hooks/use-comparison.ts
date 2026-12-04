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

export function useComparisons(buildingId: number | null, token: string) {
  const [comparisons, setComparisons] = useState<ComparisonSummary[]>([])
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const isEnabled = Boolean(buildingId && token)

  const refetch = useCallback(async () => {
    if (!buildingId || !token) {
      setComparisons([])
      return
    }
    setLoading(true)
    setError(null)
    try {
      setComparisons(await getComparisons(token, buildingId))
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load comparisons')
    } finally {
      setLoading(false)
    }
  }, [buildingId, token])

  useEffect(() => {
    if (!buildingId || !token) return
    let cancelled = false
    const load = async () => {
      setLoading(true)
      setError(null)
      try {
        const data = await getComparisons(token, buildingId)
        if (!cancelled) setComparisons(data)
      } catch (err) {
        if (!cancelled) setError(err instanceof Error ? err.message : 'Failed to load comparisons')
      } finally {
        if (!cancelled) setLoading(false)
      }
    }
    void load()
    return () => {
      cancelled = true
    }
  }, [buildingId, token])

  return { comparisons: isEnabled ? comparisons : [], loading: isEnabled ? loading : false, error, refetch }
}

export function useComparisonStatus(comparisonId: number | null, token: string) {
  const [comparison, setComparison] = useState<ComparisonSummary | null>(null)
  const [error, setError] = useState<string | null>(null)
  const intervalRef = useRef<ReturnType<typeof setInterval> | null>(null)
  const isEnabled = comparisonId !== null && token.length > 0

  useEffect(() => {
    if (!isEnabled || comparisonId === null) return

    const poll = async () => {
      try {
        const next = await getComparison(token, comparisonId)
        setComparison(next)
        setError(null)
        if (TERMINAL_STATUSES.includes(next.status) && intervalRef.current) {
          clearInterval(intervalRef.current)
          intervalRef.current = null
        }
      } catch (err) {
        setError(err instanceof Error ? err.message : 'Failed to load comparison')
      }
    }

    void poll()
    intervalRef.current = setInterval(() => {
      void poll()
    }, 3000)

    return () => {
      if (intervalRef.current) {
        clearInterval(intervalRef.current)
      }
    }
  }, [comparisonId, isEnabled, token])

  return { comparison: isEnabled ? comparison : null, error }
}

export function useComparisonDispatch(comparisonId: number | null, token: string, enabled: boolean) {
  const [dispatch, setDispatch] = useState<ComparisonDispatch | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const isEnabled = Boolean(comparisonId && token && enabled)

  useEffect(() => {
    if (!comparisonId || !token || !enabled) {
      return
    }

    let cancelled = false
    const load = async () => {
      setLoading(true)
      try {
        const next = await getComparisonDispatch(token, comparisonId)
        if (!cancelled) {
          setDispatch(next)
          setError(null)
        }
      } catch (err) {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : 'Failed to load dispatch')
        }
      } finally {
        if (!cancelled) {
          setLoading(false)
        }
      }
    }

    void load()
    return () => {
      cancelled = true
    }
  }, [comparisonId, token, enabled])

  return { dispatch: isEnabled ? dispatch : null, loading: isEnabled ? loading : false, error }
}
