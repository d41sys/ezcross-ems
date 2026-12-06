import { act, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import {
  colorRamp,
  resolveChartTheme,
  useChartTheme,
  withAlpha,
} from '@/hooks/use-chart-theme'
import { useEnvironmentRun } from '@/hooks/use-environment-run'
import { useNotifications } from '@/hooks/use-notifications'
import type { EnvironmentRun, Notification } from '@/lib/api'

vi.mock('next-auth/react', () => ({
  useSession: vi.fn(),
}))

vi.mock('@/lib/api', () => ({
  getEnvironmentRun: vi.fn(),
  getNotifications: vi.fn(),
  getUnreadNotificationCount: vi.fn(),
  markAllNotificationsRead: vi.fn(),
  markNotificationRead: vi.fn(),
}))

import { useSession } from 'next-auth/react'
import * as api from '@/lib/api'

interface Deferred<T> {
  promise: Promise<T>
  resolve: (value: T) => void
  reject: (reason?: unknown) => void
}

function createDeferred<T>(): Deferred<T> {
  let resolve!: (value: T) => void
  let reject!: (reason?: unknown) => void
  const promise = new Promise<T>((res, rej) => {
    resolve = res
    reject = rej
  })
  return { promise, resolve, reject }
}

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
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
  }
}

function makeNotification(
  id: number,
  overrides: Partial<Notification> = {},
): Notification {
  return {
    id,
    user_id: 1,
    workspace_id: null,
    type: 'experiment',
    title: `Notification ${id}`,
    body: null,
    metadata: {},
    read: false,
    created_at: '2026-07-07T10:00:00Z',
    ...overrides,
  }
}

function mockSessionToken(accessToken: string | null) {
  vi.mocked(useSession).mockReturnValue({
    data: accessToken === null ? null : { user: { accessToken } },
    status: accessToken ? 'authenticated' : 'unauthenticated',
    update: vi.fn(),
  } as unknown as ReturnType<typeof useSession>)
}

describe('useChartTheme hardening', () => {
  const originalMatchMedia = window.matchMedia
  const originalMutationObserver = globalThis.MutationObserver
  const originalGetComputedStyle = window.getComputedStyle
  let styleEl: HTMLStyleElement | null = null

  beforeEach(() => {
    document.documentElement.classList.remove('dark')
    document.documentElement.removeAttribute('data-surface-style')
  })

  afterEach(() => {
    styleEl?.remove()
    styleEl = null
    document.documentElement.classList.remove('dark')
    document.documentElement.removeAttribute('data-surface-style')
    Object.defineProperty(window, 'matchMedia', {
      configurable: true,
      writable: true,
      value: originalMatchMedia,
    })
    Object.defineProperty(window, 'getComputedStyle', {
      configurable: true,
      writable: true,
      value: originalGetComputedStyle,
    })
    Object.defineProperty(globalThis, 'MutationObserver', {
      configurable: true,
      writable: true,
      value: originalMutationObserver,
    })
    vi.restoreAllMocks()
  })

  it('returns fallback palette safely when document is unavailable (SSR)', () => {
    const originalDocumentDescriptor = Object.getOwnPropertyDescriptor(globalThis, 'document')
    Object.defineProperty(globalThis, 'document', {
      configurable: true,
      value: undefined,
    })

    try {
      const theme = resolveChartTheme()
      expect(theme.isDark).toBe(false)
      expect(theme.textColor).toMatch(/^rgb\(/)
      expect(theme.series.length).toBeGreaterThan(0)
      expect(Object.isFrozen(theme)).toBe(true)
    } finally {
      if (originalDocumentDescriptor) {
        Object.defineProperty(globalThis, 'document', originalDocumentDescriptor)
      }
    }
  })

  it('returns fallback palette safely when getComputedStyle is unavailable or throws', () => {
    Object.defineProperty(window, 'getComputedStyle', {
      configurable: true,
      writable: true,
      value: undefined,
    })
    const missingStyleTheme = resolveChartTheme()
    expect(missingStyleTheme.textColor).toMatch(/^rgb\(/)

    Object.defineProperty(window, 'getComputedStyle', {
      configurable: true,
      writable: true,
      value: () => {
        throw new Error('style engine unavailable')
      },
    })
    const throwingStyleTheme = resolveChartTheme()
    expect(throwingStyleTheme.textColor).toMatch(/^rgb\(/)
  })

  it('falls back cleanly on empty or unresolvable CSS tokens and removes probe even on error', () => {
    styleEl = document.createElement('style')
    styleEl.textContent = `
      :root {
        --text-default: ;
        --border-subtle: not-a-color;
        --interactive-primary-bg: color(srgb bad 0 0);
        --status-indigo: #123456;
      }
    `
    document.head.appendChild(styleEl)

    const initialChildCount = document.documentElement.children.length
    const theme = resolveChartTheme()

    expect(theme.textColor).toBe('rgb(20, 20, 22)')
    expect(theme.gridColor).toBe('rgb(239, 239, 242)')
    expect(theme.accent).toBe('rgb(13, 122, 66)')
    expect(theme.status.indigo).toBe('rgb(18, 52, 86)')
    expect(document.documentElement.children.length).toBe(initialChildCount)

    // Probe cleanup when getComputedStyle throws only on the probe element
    const realGetComputedStyle = originalGetComputedStyle.bind(window)
    vi.spyOn(window, 'getComputedStyle').mockImplementation((el: Element) => {
      if (el.tagName.toLowerCase() === 'span') {
        throw new Error('probe compute failure')
      }
      return realGetComputedStyle(el)
    })

    const afterProbeFailure = resolveChartTheme()
    expect(afterProbeFailure.status.indigo).toBe('rgb(18, 52, 86)')
    expect(document.documentElement.children.length).toBe(initialChildCount)
  })

  it('mounts and unmounts cleanly when MutationObserver and matchMedia are missing', () => {
    Object.defineProperty(globalThis, 'MutationObserver', {
      configurable: true,
      writable: true,
      value: undefined,
    })
    Object.defineProperty(window, 'matchMedia', {
      configurable: true,
      writable: true,
      value: undefined,
    })

    const { result, rerender, unmount } = renderHook(() => useChartTheme())
    const initial = result.current
    expect(initial.textColor).toMatch(/^rgb\(/)

    rerender()
    expect(result.current).toBe(initial)

    expect(() => unmount()).not.toThrow()
  })

  it('subscribes to matchMedia and MutationObserver and cleans both up on unmount', () => {
    styleEl = document.createElement('style')
    styleEl.textContent = `
      :root { --text-default: #111111; }
      :root.dark { --text-default: #eeeeee; }
    `
    document.head.appendChild(styleEl)

    const listeners = new Set<() => void>()
    const addEventListener = vi.fn((event: string, cb: () => void) => {
      if (event === 'change') listeners.add(cb)
    })
    const removeEventListener = vi.fn((event: string, cb: () => void) => {
      if (event === 'change') listeners.delete(cb)
    })

    Object.defineProperty(window, 'matchMedia', {
      configurable: true,
      writable: true,
      value: vi.fn(() => ({
        matches: false,
        media: '(prefers-color-scheme: dark)',
        onchange: null,
        addEventListener,
        removeEventListener,
        addListener: vi.fn(),
        removeListener: vi.fn(),
        dispatchEvent: vi.fn(),
      })),
    })

    const disconnectSpy = vi.spyOn(MutationObserver.prototype, 'disconnect')

    const { result, unmount } = renderHook(() => useChartTheme())
    const before = result.current
    expect(addEventListener).toHaveBeenCalledWith('change', expect.any(Function))

    // No-op media query change keeps referential stability
    act(() => {
      for (const listener of listeners) listener()
    })
    expect(result.current).toBe(before)

    // Real theme change via media query callback updates palette
    act(() => {
      document.documentElement.classList.add('dark')
      for (const listener of listeners) listener()
    })
    expect(result.current.isDark).toBe(true)
    expect(result.current.textColor).toBe('rgb(238, 238, 238)')

    unmount()
    expect(disconnectSpy).toHaveBeenCalledTimes(1)
    expect(removeEventListener).toHaveBeenCalledWith('change', expect.any(Function))
    expect(listeners.size).toBe(0)
  })

  it('supports legacy matchMedia addListener/removeListener cleanup', () => {
    const addListener = vi.fn()
    const removeListener = vi.fn()

    Object.defineProperty(window, 'matchMedia', {
      configurable: true,
      writable: true,
      value: vi.fn(() => ({
        matches: false,
        media: '(prefers-color-scheme: dark)',
        onchange: null,
        addListener,
        removeListener,
      })),
    })

    const { unmount } = renderHook(() => useChartTheme())
    expect(addListener).toHaveBeenCalledTimes(1)

    unmount()
    expect(removeListener).toHaveBeenCalledTimes(1)
  })

  it('handles non-finite inputs safely in withAlpha and colorRamp', () => {
    expect(withAlpha('rgb(10, 20, 30)', Number.NaN)).toBe('rgb(10, 20, 30)')
    expect(withAlpha('rgb(10, 20, 30)', Number.POSITIVE_INFINITY)).toBe('rgb(10, 20, 30)')
    expect(colorRamp('#000000', '#ffffff', Number.NaN)).toEqual(['#ffffff'])
    expect(colorRamp('#000000', '#ffffff', Number.POSITIVE_INFINITY)).toEqual(['#ffffff'])
    expect(colorRamp('#000000', '#ffffff', -2)).toEqual(['#ffffff'])
    expect(colorRamp('#000000', '#ffffff', 3.9)).toEqual([
      'rgb(0, 0, 0)',
      'rgb(128, 128, 128)',
      'rgb(255, 255, 255)',
    ])
  })
})

describe('useEnvironmentRun hardening', () => {
  beforeEach(() => {
    vi.useFakeTimers()
  })

  afterEach(() => {
    vi.useRealTimers()
    vi.clearAllMocks()
  })

  it('ignores in-flight responses and stops scheduling timers after unmount', async () => {
    const deferred = createDeferred<EnvironmentRun>()
    const mockGetRun = vi.mocked(api.getEnvironmentRun)
    mockGetRun.mockReturnValueOnce(deferred.promise)

    const { result, unmount } = renderHook(() => useEnvironmentRun('token', 1, null))

    act(() => {
      result.current.startPolling(10)
    })
    expect(mockGetRun).toHaveBeenCalledTimes(1)

    unmount()

    await act(async () => {
      deferred.resolve(makeRun(10, 'RUNNING'))
      await Promise.resolve()
    })

    await act(async () => {
      await vi.advanceTimersByTimeAsync(10_000)
    })

    expect(mockGetRun).toHaveBeenCalledTimes(1)
  })

  it('discards out-of-order stale responses even when restarting the same runId', async () => {
    const firstSlow = createDeferred<EnvironmentRun>()
    const secondFast = createDeferred<EnvironmentRun>()
    const mockGetRun = vi.mocked(api.getEnvironmentRun)
    mockGetRun
      .mockReturnValueOnce(firstSlow.promise)
      .mockReturnValueOnce(secondFast.promise)

    const { result } = renderHook(() => useEnvironmentRun('token', 1, null))

    act(() => {
      result.current.startPolling(42)
    })

    // Restart polling for the exact same runId before first request settles
    act(() => {
      result.current.startPolling(42)
    })

    // Newer request resolves first as COMPLETED
    await act(async () => {
      secondFast.resolve(makeRun(42, 'COMPLETED'))
      await Promise.resolve()
    })
    expect(result.current.status).toBe('COMPLETED')
    expect(result.current.percent).toBe(100)

    // Older slow request resolves later as RUNNING — must NOT overwrite COMPLETED or schedule a timer
    await act(async () => {
      firstSlow.resolve(makeRun(42, 'RUNNING'))
      await Promise.resolve()
    })
    expect(result.current.status).toBe('COMPLETED')
    expect(result.current.percent).toBe(100)

    await act(async () => {
      await vi.advanceTimersByTimeAsync(10_000)
    })
    expect(mockGetRun).toHaveBeenCalledTimes(2)
  })

  it('ignores in-flight responses when stopPolling is called mid-request', async () => {
    const inFlight = createDeferred<EnvironmentRun>()
    const mockGetRun = vi.mocked(api.getEnvironmentRun)
    mockGetRun.mockReturnValueOnce(inFlight.promise)

    const { result } = renderHook(() => useEnvironmentRun('token', 1, null))

    act(() => {
      result.current.startPolling(7)
    })

    act(() => {
      result.current.stopPolling()
    })
    expect(result.current.status).toBe('IDLE')
    expect(result.current.runId).toBeNull()

    await act(async () => {
      inFlight.resolve(makeRun(7, 'RUNNING'))
      await Promise.resolve()
    })

    expect(result.current.status).toBe('IDLE')
    expect(result.current.runId).toBeNull()

    await act(async () => {
      await vi.advanceTimersByTimeAsync(10_000)
    })
    expect(mockGetRun).toHaveBeenCalledTimes(1)
  })

  it('rejects invalid, non-positive, non-integer, or non-finite envId/runId and blank tokens', async () => {
    const mockGetRun = vi.mocked(api.getEnvironmentRun)

    const invalidEnvIds = [0, -1, Number.NaN, Number.POSITIVE_INFINITY, 1.5]
    for (const badEnvId of invalidEnvIds) {
      const { result, unmount } = renderHook(() => useEnvironmentRun('token', badEnvId, 5))
      await act(async () => {
        result.current.startPolling(5)
      })
      expect(result.current.status).toBe('IDLE')
      unmount()
    }

    const invalidRunIds = [0, -10, Number.NaN, Number.POSITIVE_INFINITY, 2.75]
    for (const badRunId of invalidRunIds) {
      const { result, unmount } = renderHook(() => useEnvironmentRun('token', 1, badRunId))
      await act(async () => {
        result.current.startPolling(badRunId)
      })
      expect(result.current.status).toBe('IDLE')
      unmount()
    }

    const { result, unmount } = renderHook(() => useEnvironmentRun('   ', 1, 5))
    await act(async () => {
      result.current.startPolling(5)
    })
    expect(result.current.status).toBe('IDLE')
    unmount()

    expect(mockGetRun).not.toHaveBeenCalled()
  })

  it('stops polling on CANCELLED terminal status (including lowercase variants)', async () => {
    const mockGetRun = vi.mocked(api.getEnvironmentRun)
    mockGetRun.mockResolvedValueOnce({
      ...makeRun(12, 'FAILED'),
      status: 'cancelled' as unknown as EnvironmentRun['status'],
    })

    const { result } = renderHook(() => useEnvironmentRun('token', 1, null))

    await act(async () => {
      result.current.startPolling(12)
    })

    expect(result.current.status).toBe('CANCELLED')
    expect(result.current.percent).toBe(0)
    expect(result.current.error).toBeNull()

    await act(async () => {
      await vi.advanceTimersByTimeAsync(10_000)
    })
    expect(mockGetRun).toHaveBeenCalledTimes(1)
  })

  it('handles malformed run payloads cleanly and recovers on next valid poll', async () => {
    const mockGetRun = vi.mocked(api.getEnvironmentRun)
    mockGetRun
      .mockResolvedValueOnce(null as unknown as EnvironmentRun)
      .mockResolvedValueOnce({} as unknown as EnvironmentRun)
      .mockResolvedValueOnce(makeRun(15, 'COMPLETED'))

    const { result } = renderHook(() => useEnvironmentRun('token', 1, null))

    await act(async () => {
      result.current.startPolling(15)
    })
    expect(result.current.error).toBe('Failed to fetch run status')
    expect(result.current.status).toBe('QUEUED')

    await act(async () => {
      await vi.advanceTimersByTimeAsync(2000)
    })
    expect(result.current.error).toBe('Failed to fetch run status')

    await act(async () => {
      await vi.advanceTimersByTimeAsync(2000)
    })
    expect(result.current.status).toBe('COMPLETED')
    expect(result.current.percent).toBe(100)
    expect(result.current.error).toBeNull()
  })

  it('cancels older prop-driven run polling when runId prop switches', async () => {
    const runOne = createDeferred<EnvironmentRun>()
    const runTwo = createDeferred<EnvironmentRun>()
    const mockGetRun = vi.mocked(api.getEnvironmentRun)
    mockGetRun
      .mockReturnValueOnce(runOne.promise)
      .mockReturnValueOnce(runTwo.promise)

    const { result, rerender } = renderHook(
      ({ runId }: { runId: number | null }) => useEnvironmentRun('token', 1, runId),
      { initialProps: { runId: 1 as number | null } },
    )

    await act(async () => {})
    expect(mockGetRun).toHaveBeenCalledWith('token', 1, 1)

    rerender({ runId: 2 })
    await act(async () => {})
    expect(mockGetRun).toHaveBeenCalledWith('token', 1, 2)

    await act(async () => {
      runTwo.resolve(makeRun(2, 'COMPLETED'))
      await Promise.resolve()
    })
    expect(result.current.runId).toBe(2)
    expect(result.current.status).toBe('COMPLETED')

    // Late resolution from run 1 must not clobber run 2
    await act(async () => {
      runOne.resolve(makeRun(1, 'FAILED', 'stale failure'))
      await Promise.resolve()
    })
    expect(result.current.runId).toBe(2)
    expect(result.current.status).toBe('COMPLETED')
    expect(result.current.error).toBeNull()
  })

  it('stops polling and transitions to FAILED after exceeding MAX_POLL_ATTEMPTS', async () => {
    const mockGetRun = vi.mocked(api.getEnvironmentRun)
    mockGetRun.mockResolvedValue(makeRun(99, 'RUNNING'))

    const { result } = renderHook(() => useEnvironmentRun('token', 1, null))

    await act(async () => {
      result.current.startPolling(99)
    })

    // 90 successful RUNNING polls; attempt 91 triggers timeout without another API call
    await act(async () => {
      await vi.advanceTimersByTimeAsync(95 * 2000)
    })

    expect(result.current.status).toBe('FAILED')
    expect(result.current.percent).toBe(0)
    expect(result.current.error).toBe('Simulation timed out.')
    expect(mockGetRun).toHaveBeenCalledTimes(90)
  })
})

describe('useNotifications hardening', () => {
  beforeEach(() => {
    vi.useFakeTimers()
    mockSessionToken('token-1')
    Object.defineProperty(document, 'visibilityState', {
      configurable: true,
      value: 'visible',
    })
  })

  afterEach(() => {
    vi.useRealTimers()
    vi.clearAllMocks()
    vi.restoreAllMocks()
    Object.defineProperty(document, 'visibilityState', {
      configurable: true,
      value: 'visible',
    })
  })

  it('cleans up polling interval and visibilitychange listener on unmount and ignores late responses', async () => {
    const initialLoad = createDeferred<Notification[]>()
    vi.mocked(api.getNotifications).mockReturnValueOnce(initialLoad.promise)
    vi.mocked(api.getUnreadNotificationCount).mockResolvedValue({ count: 3 })

    const addSpy = vi.spyOn(document, 'addEventListener')
    const removeSpy = vi.spyOn(document, 'removeEventListener')

    const { unmount } = renderHook(() => useNotifications())

    expect(addSpy).toHaveBeenCalledWith('visibilitychange', expect.any(Function))

    unmount()

    expect(removeSpy).toHaveBeenCalledWith('visibilitychange', expect.any(Function))

    // Resolving after unmount should not throw or schedule further work
    await act(async () => {
      initialLoad.resolve([makeNotification(1)])
      await Promise.resolve()
    })

    await act(async () => {
      await vi.advanceTimersByTimeAsync(90_000)
    })
    expect(api.getUnreadNotificationCount).not.toHaveBeenCalled()
  })

  it('prevents older slow refresh responses from overwriting newer fast responses', async () => {
    const initialLoad = createDeferred<Notification[]>()
    const slowRefresh = createDeferred<Notification[]>()
    const fastRefresh = createDeferred<Notification[]>()

    vi.mocked(api.getNotifications)
      .mockReturnValueOnce(initialLoad.promise)
      .mockReturnValueOnce(slowRefresh.promise)
      .mockReturnValueOnce(fastRefresh.promise)

    const { result, unmount } = renderHook(() => useNotifications())

    await act(async () => {
      initialLoad.resolve([makeNotification(1)])
      await Promise.resolve()
    })
    expect(result.current.notifications).toHaveLength(1)

    let pSlow!: Promise<void>
    let pFast!: Promise<void>
    act(() => {
      pSlow = result.current.refresh()
      pFast = result.current.refresh()
    })

    await act(async () => {
      fastRefresh.resolve([makeNotification(2), makeNotification(3)])
      await pFast
    })
    expect(result.current.notifications.map((n) => n.id)).toEqual([2, 3])
    expect(result.current.unreadCount).toBe(2)

    await act(async () => {
      slowRefresh.resolve([makeNotification(999)])
      await pSlow
    })
    expect(result.current.notifications.map((n) => n.id)).toEqual([2, 3])
    expect(result.current.unreadCount).toBe(2)

    unmount()
  })

  it('prevents stale unread-count poll and stale list fetch from overwriting markAllRead', async () => {
    const stalePoll = createDeferred<{ count: number }>()
    const staleList = createDeferred<Notification[]>()

    vi.mocked(api.getNotifications)
      .mockResolvedValueOnce([makeNotification(1), makeNotification(2)])
      .mockReturnValueOnce(staleList.promise)
    vi.mocked(api.getUnreadNotificationCount).mockReturnValueOnce(stalePoll.promise)
    vi.mocked(api.markAllNotificationsRead).mockResolvedValue()

    const { result, unmount } = renderHook(() => useNotifications())
    await act(async () => {})
    expect(result.current.unreadCount).toBe(2)

    // Start a slow unread poll and a slow list refresh
    let refreshPromise!: Promise<void>
    act(() => {
      vi.advanceTimersByTime(30_000)
      refreshPromise = result.current.refresh()
    })
    expect(api.getUnreadNotificationCount).toHaveBeenCalledTimes(1)

    // Mark all read completes before the slow requests settle
    await act(async () => {
      await result.current.markAllRead()
    })
    expect(result.current.unreadCount).toBe(0)
    expect(result.current.notifications.every((n) => n.read)).toBe(true)

    // Stale poll and stale list resolve afterwards — neither may revert unread state
    await act(async () => {
      stalePoll.resolve({ count: 7 })
      staleList.resolve([makeNotification(1, { read: false })])
      await refreshPromise
    })
    expect(result.current.unreadCount).toBe(0)
    expect(result.current.notifications.every((n) => n.read)).toBe(true)

    unmount()
  })

  it('ignores invalid notification IDs, deduplicates concurrent markAsRead, and does not double-decrement', async () => {
    const firstMark = createDeferred<Notification>()
    vi.mocked(api.getNotifications).mockResolvedValueOnce([
      makeNotification(1, { read: false }),
      makeNotification(2, { read: true }),
    ])
    vi.mocked(api.markNotificationRead)
      .mockReturnValueOnce(firstMark.promise)
      .mockResolvedValueOnce(makeNotification(2, { read: true }))

    const { result, unmount } = renderHook(() => useNotifications())
    await act(async () => {})
    expect(result.current.unreadCount).toBe(1)

    // Invalid IDs are ignored with zero API calls
    await act(async () => {
      await result.current.markAsRead(0)
      await result.current.markAsRead(-5)
      await result.current.markAsRead(Number.NaN)
      await result.current.markAsRead(Number.POSITIVE_INFINITY)
      await result.current.markAsRead(1.5)
    })
    expect(api.markNotificationRead).not.toHaveBeenCalled()

    // Two concurrent markAsRead(1) calls coalesce into one API request
    let p1!: Promise<void>
    let p2!: Promise<void>
    act(() => {
      p1 = result.current.markAsRead(1)
      p2 = result.current.markAsRead(1)
    })
    expect(api.markNotificationRead).toHaveBeenCalledTimes(1)

    await act(async () => {
      firstMark.resolve(makeNotification(1, { read: true }))
      await Promise.all([p1, p2])
    })
    expect(result.current.unreadCount).toBe(0)
    expect(result.current.notifications[0]?.read).toBe(true)

    // Marking an already-read notification does not double-decrement
    await act(async () => {
      await result.current.markAsRead(2)
    })
    expect(result.current.unreadCount).toBe(0)

    unmount()
  })

  it('handles malformed/non-array payloads without crashing and recovers cleanly on next valid fetch', async () => {
    vi.mocked(api.getNotifications)
      .mockResolvedValueOnce({ items: [] } as unknown as Notification[])
      .mockResolvedValueOnce([
        makeNotification(1),
        null as unknown as Notification,
        { id: -3, title: 'bad', read: false } as unknown as Notification,
        { id: 2 } as unknown as Notification,
      ])
    vi.mocked(api.getUnreadNotificationCount)
      .mockResolvedValueOnce({ count: Number.NaN })
      .mockResolvedValueOnce({ count: 5 })

    const { result, unmount } = renderHook(() => useNotifications())
    await act(async () => {})

    // Non-array payload sets error without crashing or corrupting notifications array
    expect(result.current.notifications).toEqual([])
    expect(result.current.error).toBe('Unable to load notifications')

    // Valid array with mixed malformed entries recovers and filters out invalid entries
    await act(async () => {
      await result.current.refresh()
    })
    expect(result.current.notifications.map((n) => n.id)).toEqual([1])
    expect(result.current.unreadCount).toBe(1)
    expect(result.current.error).toBeNull()

    // Malformed unread count poll surfaces error without corrupting unreadCount
    await act(async () => {
      await vi.advanceTimersByTimeAsync(30_000)
    })
    expect(result.current.unreadCount).toBe(1)
    expect(result.current.error).toBe('Unable to load notifications')

    // Next valid poll recovers cleanly
    await act(async () => {
      await vi.advanceTimersByTimeAsync(30_000)
    })
    expect(result.current.unreadCount).toBe(5)
    expect(result.current.error).toBeNull()

    unmount()
  })

  it('pauses interval polling while hidden, avoids overlapping polls, and syncs on visibilitychange', async () => {
    const slowPoll = createDeferred<{ count: number }>()
    vi.mocked(api.getNotifications).mockResolvedValueOnce([])
    vi.mocked(api.getUnreadNotificationCount)
      .mockReturnValueOnce(slowPoll.promise)
      .mockResolvedValueOnce({ count: 6 })

    const { result, unmount } = renderHook(() => useNotifications())
    await act(async () => {})

    // Hidden tab skips interval polling
    Object.defineProperty(document, 'visibilityState', {
      configurable: true,
      value: 'hidden',
    })
    await act(async () => {
      await vi.advanceTimersByTimeAsync(60_000)
    })
    expect(api.getUnreadNotificationCount).not.toHaveBeenCalled()

    // Returning to visible triggers an immediate sync
    Object.defineProperty(document, 'visibilityState', {
      configurable: true,
      value: 'visible',
    })
    act(() => {
      document.dispatchEvent(new Event('visibilitychange'))
    })
    expect(api.getUnreadNotificationCount).toHaveBeenCalledTimes(1)

    // While slowPoll is still in flight, next interval tick must not overlap
    await act(async () => {
      await vi.advanceTimersByTimeAsync(30_000)
    })
    expect(api.getUnreadNotificationCount).toHaveBeenCalledTimes(1)

    // Resolve first poll, then next interval tick runs normally
    await act(async () => {
      slowPoll.resolve({ count: 2 })
      await Promise.resolve()
    })
    expect(result.current.unreadCount).toBe(2)

    await act(async () => {
      await vi.advanceTimersByTimeAsync(30_000)
    })
    expect(api.getUnreadNotificationCount).toHaveBeenCalledTimes(2)
    expect(result.current.unreadCount).toBe(6)

    unmount()
  })

  it('clears state on logout and discards in-flight responses from the previous session', async () => {
    const sessionOneFetch = createDeferred<Notification[]>()
    vi.mocked(api.getNotifications)
      .mockReturnValueOnce(sessionOneFetch.promise)
      .mockResolvedValueOnce([makeNotification(20, { title: 'User 2' })])

    const { result, rerender, unmount } = renderHook(() => useNotifications())
    expect(api.getNotifications).toHaveBeenCalledWith('token-1', { limit: 20 })

    // Log out before session 1 resolves
    mockSessionToken(null)
    rerender()

    await act(async () => {
      sessionOneFetch.resolve([makeNotification(10, { title: 'User 1' })])
      await Promise.resolve()
    })

    expect(result.current.notifications).toEqual([])
    expect(result.current.unreadCount).toBe(0)
    expect(result.current.error).toBeNull()

    // Log in as user 2
    mockSessionToken('token-2')
    rerender()
    await act(async () => {})

    expect(api.getNotifications).toHaveBeenCalledWith('token-2', { limit: 20 })
    expect(result.current.notifications.map((n) => n.id)).toEqual([20])
    expect(result.current.unreadCount).toBe(1)

    unmount()
  })
})
