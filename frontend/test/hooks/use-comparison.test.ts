import { act, renderHook, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import type { ComparisonDispatch, ComparisonSummary } from '@/lib/api'

vi.mock('@/lib/api', () => ({
  getComparisons: vi.fn(),
  getComparison: vi.fn(),
  getComparisonDispatch: vi.fn(),
}))

import * as api from '@/lib/api'
import {
  useComparisonDispatch,
  useComparisons,
  useComparisonStatus,
} from '@/hooks/use-comparison'

function createDeferred<T>() {
  let resolve!: (value: T) => void
  let reject!: (reason?: unknown) => void
  const promise = new Promise<T>((res, rej) => {
    resolve = res
    reject = rej
  })
  return { promise, resolve, reject }
}

function makeComparison(
  id: number,
  status: ComparisonSummary['status'] = 'COMPLETED',
  overrides: Partial<ComparisonSummary> = {},
): ComparisonSummary {
  return {
    id,
    building_id: 1,
    year: 2024,
    pv_factor: 1,
    bat_capacity_kwh: 10,
    bat_power_kw: 5,
    soc_min: 0.1,
    soc_max: 0.9,
    soc_initial: 0.5,
    charge_efficiency: 0.95,
    discharge_efficiency: 0.95,
    power_contract_kw: 25,
    status,
    task_id: null,
    error_message: null,
    rule_based_kpis: null,
    milp_kpis: null,
    mpc_kpis: null,
    mpc_horizon_hours: 24,
    mpc_step_hours: 1,
    created_at: '2026-01-01T00:00:00Z',
    completed_at: status === 'COMPLETED' ? '2026-01-01T00:05:00Z' : null,
    solve_time_s: status === 'COMPLETED' ? 12.5 : null,
    ...overrides,
  }
}

function makeDispatch(timestamps: string[] = ['2026-01-01T00:00:00Z']): ComparisonDispatch {
  return {
    timestamps,
    rule_based: { grid_kw: [1.5] },
    milp: { grid_kw: [1.2] },
    mpc: { grid_kw: [1.3] },
  }
}

afterEach(() => {
  vi.useRealTimers()
  vi.clearAllMocks()
})

describe('useComparisons', () => {
  it('loads comparisons on mount and supports refetch', async () => {
    const first = [makeComparison(1)]
    const second = [makeComparison(2), makeComparison(1)]
    vi.mocked(api.getComparisons)
      .mockResolvedValueOnce(first)
      .mockResolvedValueOnce(second)

    const { result } = renderHook(() => useComparisons(10, 'tok'))

    await waitFor(() => expect(result.current.comparisons).toEqual(first))
    expect(result.current.loading).toBe(false)
    expect(result.current.error).toBeNull()
    expect(api.getComparisons).toHaveBeenCalledWith('tok', 10)

    await act(async () => {
      await result.current.refetch()
    })

    expect(result.current.comparisons).toEqual(second)
    expect(result.current.loading).toBe(false)
    expect(result.current.error).toBeNull()
  })

  it('ignores out-of-order stale responses from concurrent refetch calls', async () => {
    const slowFirst = createDeferred<ComparisonSummary[]>()
    const fastSecond = createDeferred<ComparisonSummary[]>()
    vi.mocked(api.getComparisons)
      .mockReturnValueOnce(slowFirst.promise)
      .mockReturnValueOnce(fastSecond.promise)

    const { result } = renderHook(() => useComparisons(10, 'tok'))

    // Kick off a newer refetch while initial load is still in-flight
    let refetchPromise!: Promise<void>
    act(() => {
      refetchPromise = result.current.refetch()
    })

    const newerData = [makeComparison(99)]
    await act(async () => {
      fastSecond.resolve(newerData)
      await refetchPromise
    })
    expect(result.current.comparisons).toEqual(newerData)
    expect(result.current.loading).toBe(false)

    // Older response resolves late — must NOT overwrite newer data
    await act(async () => {
      slowFirst.resolve([makeComparison(1)])
      await slowFirst.promise
    })
    expect(result.current.comparisons).toEqual(newerData)
    expect(result.current.error).toBeNull()
  })

  it('ignores out-of-order stale rejection after a newer refetch succeeds', async () => {
    const slowFirst = createDeferred<ComparisonSummary[]>()
    const fastSecond = createDeferred<ComparisonSummary[]>()
    vi.mocked(api.getComparisons)
      .mockReturnValueOnce(slowFirst.promise)
      .mockReturnValueOnce(fastSecond.promise)

    const { result } = renderHook(() => useComparisons(10, 'tok'))

    let refetchPromise!: Promise<void>
    act(() => {
      refetchPromise = result.current.refetch()
    })

    const newerData = [makeComparison(42)]
    await act(async () => {
      fastSecond.resolve(newerData)
      await refetchPromise
    })

    await act(async () => {
      slowFirst.reject(new Error('Stale network error'))
      await slowFirst.promise.catch(() => {})
    })
    expect(result.current.comparisons).toEqual(newerData)
    expect(result.current.error).toBeNull()
  })

  it('clears stale comparisons and error when disabled or buildingId changes', async () => {
    vi.mocked(api.getComparisons)
      .mockRejectedValueOnce(new Error('Building 1 failed'))
      .mockResolvedValueOnce([makeComparison(20, 'COMPLETED', { building_id: 2 })])

    const { result, rerender } = renderHook(
      ({ buildingId, token }: { buildingId: number | null; token: string }) =>
        useComparisons(buildingId, token),
      { initialProps: { buildingId: 1 as number | null, token: 'tok' } },
    )

    await waitFor(() => expect(result.current.error).toBe('Building 1 failed'))

    // Disable hook -> must clear both data and error
    rerender({ buildingId: null, token: 'tok' })
    expect(result.current.comparisons).toEqual([])
    expect(result.current.loading).toBe(false)
    expect(result.current.error).toBeNull()

    // Switch to building 2 -> loads fresh data with no stale error
    rerender({ buildingId: 2, token: 'tok' })
    await waitFor(() => expect(result.current.comparisons).toHaveLength(1))
    expect(result.current.comparisons[0]?.id).toBe(20)
    expect(result.current.error).toBeNull()
  })

  it('discards stale responses when buildingId changes mid-flight or on unmount', async () => {
    const b1Deferred = createDeferred<ComparisonSummary[]>()
    const b2Deferred = createDeferred<ComparisonSummary[]>()
    vi.mocked(api.getComparisons)
      .mockReturnValueOnce(b1Deferred.promise)
      .mockReturnValueOnce(b2Deferred.promise)

    const { result, rerender, unmount } = renderHook(
      ({ buildingId }: { buildingId: number | null }) => useComparisons(buildingId, 'tok'),
      { initialProps: { buildingId: 1 as number | null } },
    )

    rerender({ buildingId: 2 })

    await act(async () => {
      b1Deferred.resolve([makeComparison(1, 'COMPLETED', { building_id: 1 })])
      await b1Deferred.promise
    })
    // Stale response from building 1 must be ignored
    expect(result.current.comparisons).toEqual([])

    unmount()
    await act(async () => {
      b2Deferred.resolve([makeComparison(2, 'COMPLETED', { building_id: 2 })])
      await b2Deferred.promise
    })
  })
})

describe('useComparisonStatus', () => {
  it('polls until COMPLETED and then stops scheduling further requests', async () => {
    vi.useFakeTimers()
    vi.mocked(api.getComparison)
      .mockResolvedValueOnce(makeComparison(5, 'PENDING'))
      .mockResolvedValueOnce(makeComparison(5, 'RUNNING'))
      .mockResolvedValueOnce(makeComparison(5, 'COMPLETED'))

    const { result } = renderHook(() => useComparisonStatus(5, 'tok'))

    await act(async () => {})
    expect(result.current.comparison?.status).toBe('PENDING')
    expect(api.getComparison).toHaveBeenCalledTimes(1)

    await act(async () => {
      await vi.advanceTimersByTimeAsync(3000)
    })
    expect(result.current.comparison?.status).toBe('RUNNING')
    expect(api.getComparison).toHaveBeenCalledTimes(2)

    await act(async () => {
      await vi.advanceTimersByTimeAsync(3000)
    })
    expect(result.current.comparison?.status).toBe('COMPLETED')
    expect(api.getComparison).toHaveBeenCalledTimes(3)

    // Advance well past poll interval — no more polls after COMPLETED
    await act(async () => {
      await vi.advanceTimersByTimeAsync(15_000)
    })
    expect(api.getComparison).toHaveBeenCalledTimes(3)
  })

  it('stops polling immediately when status reaches FAILED', async () => {
    vi.useFakeTimers()
    vi.mocked(api.getComparison).mockResolvedValueOnce(
      makeComparison(6, 'FAILED', { error_message: 'Solver diverged' }),
    )

    const { result } = renderHook(() => useComparisonStatus(6, 'tok'))

    await act(async () => {})
    expect(result.current.comparison?.status).toBe('FAILED')
    expect(api.getComparison).toHaveBeenCalledTimes(1)

    await act(async () => {
      await vi.advanceTimersByTimeAsync(12_000)
    })
    expect(api.getComparison).toHaveBeenCalledTimes(1)
  })

  it('does not stack overlapping requests while a slow poll is in-flight', async () => {
    vi.useFakeTimers()
    const slowFirst = createDeferred<ComparisonSummary>()
    vi.mocked(api.getComparison)
      .mockReturnValueOnce(slowFirst.promise)
      .mockResolvedValueOnce(makeComparison(7, 'COMPLETED'))

    const { result } = renderHook(() => useComparisonStatus(7, 'tok'))

    expect(api.getComparison).toHaveBeenCalledTimes(1)

    // Advance 9 seconds while first request is still pending — must NOT fire overlapping polls
    await act(async () => {
      await vi.advanceTimersByTimeAsync(9000)
    })
    expect(api.getComparison).toHaveBeenCalledTimes(1)

    // Resolve first request -> schedules next poll 3000ms AFTER resolution
    await act(async () => {
      slowFirst.resolve(makeComparison(7, 'RUNNING'))
      await slowFirst.promise
    })
    expect(result.current.comparison?.status).toBe('RUNNING')
    expect(api.getComparison).toHaveBeenCalledTimes(1)

    await act(async () => {
      await vi.advanceTimersByTimeAsync(3000)
    })
    expect(api.getComparison).toHaveBeenCalledTimes(2)
    expect(result.current.comparison?.status).toBe('COMPLETED')
  })

  it('discards stale responses on comparisonId change and clears stale data/error when disabled', async () => {
    vi.useFakeTimers()
    const id1Deferred = createDeferred<ComparisonSummary>()
    vi.mocked(api.getComparison)
      .mockReturnValueOnce(id1Deferred.promise)
      .mockRejectedValueOnce(new Error('Network timeout'))

    const { result, rerender } = renderHook(
      ({ id, token }: { id: number | null; token: string }) => useComparisonStatus(id, token),
      { initialProps: { id: 1 as number | null, token: 'tok' } },
    )

    // Switch to ID 2 before ID 1 resolves
    rerender({ id: 2, token: 'tok' })
    await act(async () => {})
    expect(result.current.error).toBe('Network timeout')
    expect(result.current.comparison).toBeNull()

    // Late resolution from ID 1 must be ignored and must not clear ID 2 error or schedule extra polls
    await act(async () => {
      id1Deferred.resolve(makeComparison(1, 'RUNNING'))
      await id1Deferred.promise
    })
    expect(result.current.comparison).toBeNull()
    expect(result.current.error).toBe('Network timeout')

    // Disable hook -> returns null comparison AND null error
    rerender({ id: null, token: 'tok' })
    expect(result.current.comparison).toBeNull()
    expect(result.current.error).toBeNull()

    // No timers should fire after disabling
    const callsBefore = vi.mocked(api.getComparison).mock.calls.length
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10_000)
    })
    expect(api.getComparison).toHaveBeenCalledTimes(callsBefore)
  })

  it('clears pending poll timer and ignores late responses on unmount', async () => {
    vi.useFakeTimers()
    const inFlight = createDeferred<ComparisonSummary>()
    vi.mocked(api.getComparison).mockReturnValueOnce(inFlight.promise)

    const { unmount } = renderHook(() => useComparisonStatus(8, 'tok'))
    expect(api.getComparison).toHaveBeenCalledTimes(1)

    unmount()

    await act(async () => {
      inFlight.resolve(makeComparison(8, 'RUNNING'))
      await inFlight.promise
    })

    await act(async () => {
      await vi.advanceTimersByTimeAsync(10_000)
    })
    expect(api.getComparison).toHaveBeenCalledTimes(1)
  })

  it('recovers cleanly on subsequent poll after a transient error', async () => {
    vi.useFakeTimers()
    vi.mocked(api.getComparison)
      .mockRejectedValueOnce(new Error('Transient 502'))
      .mockResolvedValueOnce(makeComparison(9, 'COMPLETED'))

    const { result } = renderHook(() => useComparisonStatus(9, 'tok'))

    await act(async () => {})
    expect(result.current.error).toBe('Transient 502')
    expect(result.current.comparison).toBeNull()

    await act(async () => {
      await vi.advanceTimersByTimeAsync(3000)
    })
    expect(result.current.error).toBeNull()
    expect(result.current.comparison?.status).toBe('COMPLETED')
    expect(api.getComparison).toHaveBeenCalledTimes(2)
  })
})

describe('useComparisonDispatch', () => {
  it('loads dispatch when enabled and clears data/error when disabled', async () => {
    const payload = makeDispatch()
    vi.mocked(api.getComparisonDispatch).mockResolvedValueOnce(payload)

    const { result, rerender } = renderHook(
      ({ id, enabled }: { id: number | null; enabled: boolean }) =>
        useComparisonDispatch(id, 'tok', enabled),
      { initialProps: { id: 10 as number | null, enabled: false } },
    )

    expect(api.getComparisonDispatch).not.toHaveBeenCalled()
    expect(result.current.dispatch).toBeNull()
    expect(result.current.loading).toBe(false)
    expect(result.current.error).toBeNull()

    rerender({ id: 10, enabled: true })
    await waitFor(() => expect(result.current.dispatch).toEqual(payload))
    expect(result.current.loading).toBe(false)
    expect(result.current.error).toBeNull()

    // Disabling clears dispatch immediately
    rerender({ id: 10, enabled: false })
    expect(result.current.dispatch).toBeNull()
    expect(result.current.loading).toBe(false)
    expect(result.current.error).toBeNull()
  })

  it('clears stale error when disabled and ignores stale in-flight responses on ID change or unmount', async () => {
    const id1Deferred = createDeferred<ComparisonDispatch>()
    const id2Payload = makeDispatch(['2026-02-01T00:00:00Z'])
    vi.mocked(api.getComparisonDispatch)
      .mockReturnValueOnce(id1Deferred.promise)
      .mockResolvedValueOnce(id2Payload)
      .mockRejectedValueOnce(new Error('Dispatch failed'))

    const { result, rerender, unmount } = renderHook(
      ({ id, enabled }: { id: number | null; enabled: boolean }) =>
        useComparisonDispatch(id, 'tok', enabled),
      { initialProps: { id: 1 as number | null, enabled: true } },
    )

    // Switch to ID 2 before ID 1 resolves
    rerender({ id: 2, enabled: true })
    await waitFor(() => expect(result.current.dispatch).toEqual(id2Payload))

    // Late resolution from ID 1 must be ignored
    await act(async () => {
      id1Deferred.resolve(makeDispatch(['2026-01-01T00:00:00Z']))
      await id1Deferred.promise
    })
    expect(result.current.dispatch).toEqual(id2Payload)

    // Switch to ID 3 -> clears ID 2 dispatch immediately and surfaces ID 3 error
    rerender({ id: 3, enabled: true })
    expect(result.current.dispatch).toBeNull()
    await waitFor(() => expect(result.current.error).toBe('Dispatch failed'))

    // Disable -> stale error must NOT leak
    rerender({ id: 3, enabled: false })
    expect(result.current.error).toBeNull()
    expect(result.current.dispatch).toBeNull()

    unmount()
  })
})
