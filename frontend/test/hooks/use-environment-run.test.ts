import { renderHook, act } from '@testing-library/react'
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'

import { useEnvironmentRun } from '@/hooks/use-environment-run'
import type { EnvironmentRun } from '@/lib/api'

// ── Module mock ──────────────────────────────────────────────────────────────
vi.mock('@/lib/api', () => ({
  getEnvironmentRun: vi.fn(),
}))

// Imported AFTER the mock so we get the mocked version.
import * as api from '@/lib/api'

// ── Factory helper ───────────────────────────────────────────────────────────
function makeRun(
  id: number,
  status: EnvironmentRun['status'],
  error_message: string | null = null,
): EnvironmentRun {
  return {
    id,
    environment_id: 1,
    status,
    algorithm: 'troef',
    selected_simulation_ids: [],
    input_metadata_snapshot: {},
    result_summary: null,
    error_message,
    celery_task_id: null,
    started_at: null,
    completed_at: null,
    created_at: '2024-01-01T00:00:00Z',
    updated_at: '2024-01-01T00:00:00Z',
  }
}

// ── Tests ────────────────────────────────────────────────────────────────────
describe('useEnvironmentRun', () => {
  beforeEach(() => {
    vi.useFakeTimers()
  })

  afterEach(() => {
    vi.useRealTimers()
    vi.clearAllMocks()
  })

  // ── Initial state ──────────────────────────────────────────────────────────

  it('initialises with IDLE state when no runId is provided', () => {
    const { result } = renderHook(() => useEnvironmentRun('token', 1, null))

    expect(result.current.status).toBe('IDLE')
    expect(result.current.percent).toBe(0)
    expect(result.current.runId).toBeNull()
    expect(result.current.error).toBeNull()
  })

  // ── startPolling ───────────────────────────────────────────────────────────

  it('startPolling immediately sets status to QUEUED with 10 percent', async () => {
    vi.mocked(api.getEnvironmentRun).mockResolvedValue(makeRun(1, 'RUNNING'))

    const { result } = renderHook(() => useEnvironmentRun('token', 1, null))

    // Use a synchronous act wrapper to capture the synchronous state change
    // before the async poll microtask settles.
    act(() => {
      result.current.startPolling(1)
    })

    expect(result.current.status).toBe('QUEUED')
    expect(result.current.runId).toBe(1)
    expect(result.current.percent).toBe(10)

    // Flush remaining microtasks to avoid pending-promise warnings.
    await act(async () => {})
  })

  it('transitions QUEUED → RUNNING → COMPLETED across two poll cycles', async () => {
    const mockGetRun = vi.mocked(api.getEnvironmentRun)
    mockGetRun
      .mockResolvedValueOnce(makeRun(1, 'RUNNING'))
      .mockResolvedValueOnce(makeRun(1, 'COMPLETED'))

    const { result } = renderHook(() => useEnvironmentRun('token', 1, null))

    // First poll: startPolling fires poll() immediately.
    await act(async () => {
      result.current.startPolling(1)
    })

    expect(result.current.status).toBe('RUNNING')
    expect(result.current.percent).toBe(50)

    // Second poll: advance the 2-second timer.
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2000)
    })

    expect(result.current.status).toBe('COMPLETED')
    expect(result.current.percent).toBe(100)
    expect(result.current.runId).toBe(1)
    expect(result.current.error).toBeNull()
  })

  it('stops scheduling further polls once COMPLETED is reached', async () => {
    const mockGetRun = vi.mocked(api.getEnvironmentRun)
    mockGetRun.mockResolvedValueOnce(makeRun(1, 'COMPLETED'))

    const { result } = renderHook(() => useEnvironmentRun('token', 1, null))

    await act(async () => {
      result.current.startPolling(1)
    })

    expect(result.current.status).toBe('COMPLETED')

    // Advance well past the polling interval — no more calls expected.
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10_000)
    })

    expect(mockGetRun).toHaveBeenCalledTimes(1)
  })

  // ── FAILED status ──────────────────────────────────────────────────────────

  it('handles FAILED status: sets percent to 0 and stops polling', async () => {
    const mockGetRun = vi.mocked(api.getEnvironmentRun)
    mockGetRun.mockResolvedValueOnce(makeRun(1, 'FAILED', 'Worker crashed'))

    const { result } = renderHook(() => useEnvironmentRun('token', 1, null))

    await act(async () => {
      result.current.startPolling(1)
    })

    expect(result.current.status).toBe('FAILED')
    expect(result.current.percent).toBe(0)
    expect(result.current.error).toBe('Worker crashed')

    // No further polls after FAILED.
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10_000)
    })

    expect(mockGetRun).toHaveBeenCalledTimes(1)
  })

  // ── stopPolling ────────────────────────────────────────────────────────────

  it('stopPolling resets state back to IDLE', async () => {
    vi.mocked(api.getEnvironmentRun).mockResolvedValue(makeRun(1, 'RUNNING'))

    const { result } = renderHook(() => useEnvironmentRun('token', 1, null))

    await act(async () => {
      result.current.startPolling(1)
    })

    expect(result.current.status).toBe('RUNNING')

    act(() => {
      result.current.stopPolling()
    })

    expect(result.current.status).toBe('IDLE')
    expect(result.current.runId).toBeNull()
    expect(result.current.percent).toBe(0)
    expect(result.current.error).toBeNull()
  })

  it('stopPolling cancels the pending timer so no further fetches are made', async () => {
    const mockGetRun = vi.mocked(api.getEnvironmentRun)
    mockGetRun.mockResolvedValue(makeRun(1, 'RUNNING'))

    const { result } = renderHook(() => useEnvironmentRun('token', 1, null))

    await act(async () => {
      result.current.startPolling(1)
    })

    // The first poll has already fired (1 call). A timer is now queued.
    act(() => {
      result.current.stopPolling()
    })

    await act(async () => {
      await vi.advanceTimersByTimeAsync(10_000)
    })

    // Should still be exactly 1 – the timer was cleared by stopPolling.
    expect(mockGetRun).toHaveBeenCalledTimes(1)
  })

  // ── Error recovery ─────────────────────────────────────────────────────────

  it('sets error message on fetch failure and retries on next tick', async () => {
    const mockGetRun = vi.mocked(api.getEnvironmentRun)
    mockGetRun
      .mockRejectedValueOnce(new Error('Network error'))
      .mockResolvedValueOnce(makeRun(1, 'COMPLETED'))

    const { result } = renderHook(() => useEnvironmentRun('token', 1, null))

    await act(async () => {
      result.current.startPolling(1)
    })

    // After the failure the hook stores an error but keeps the previous status.
    expect(result.current.error).toBe('Failed to fetch run status')

    // Advance timer so the retry fires.
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2000)
    })

    expect(result.current.status).toBe('COMPLETED')
    expect(result.current.error).toBeNull()
  })

  // ── Token / envId guards ───────────────────────────────────────────────────

  it('does not call getEnvironmentRun when token is null', async () => {
    const mockGetRun = vi.mocked(api.getEnvironmentRun)

    const { result } = renderHook(() => useEnvironmentRun(null, 1, null))

    await act(async () => {
      result.current.startPolling(1)
    })

    expect(mockGetRun).not.toHaveBeenCalled()
  })

  it('does not call getEnvironmentRun when envId is null', async () => {
    const mockGetRun = vi.mocked(api.getEnvironmentRun)

    const { result } = renderHook(() => useEnvironmentRun('token', null, null))

    await act(async () => {
      result.current.startPolling(1)
    })

    expect(mockGetRun).not.toHaveBeenCalled()
  })

  // ── Auto-start from prop ───────────────────────────────────────────────────

  it('auto-starts polling when runId prop is provided (not null)', async () => {
    const mockGetRun = vi.mocked(api.getEnvironmentRun)
    mockGetRun.mockResolvedValue(makeRun(5, 'COMPLETED'))

    const { result } = renderHook(() => useEnvironmentRun('token', 1, 5))

    // Wait for the useEffect-triggered poll to settle.
    await act(async () => {})

    expect(result.current.status).toBe('COMPLETED')
    expect(result.current.runId).toBe(5)
    expect(mockGetRun).toHaveBeenCalledWith('token', 1, 5)
  })

  // ── PENDING status ─────────────────────────────────────────────────────────

  it('maps PENDING status to 10 percent and continues polling', async () => {
    const mockGetRun = vi.mocked(api.getEnvironmentRun)
    mockGetRun
      .mockResolvedValueOnce(makeRun(1, 'PENDING'))
      .mockResolvedValueOnce(makeRun(1, 'COMPLETED'))

    const { result } = renderHook(() => useEnvironmentRun('token', 1, null))

    await act(async () => {
      result.current.startPolling(1)
    })

    expect(result.current.status).toBe('PENDING')
    expect(result.current.percent).toBe(10)

    await act(async () => {
      await vi.advanceTimersByTimeAsync(2000)
    })

    expect(result.current.status).toBe('COMPLETED')
  })
})
