import { renderHook, act } from '@testing-library/react'
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'

import { useEnvironmentAutosave } from '@/app/(dashboard)/environments/[id]/hooks/use-environment-autosave'
import { extractGridCanvasState } from '@/lib/environment-metadata'
import type { Environment } from '@/lib/api'

vi.mock('@/lib/api', () => ({
  ApiError: class ApiError extends Error {
    constructor(readonly status: number) {
      super(`API error ${status}`)
    }
  },
  updateEnvironment: vi.fn(),
}))

import * as api from '@/lib/api'
import { ApiError } from '@/lib/api'

const env = { id: 11, metadata: null } as unknown as Environment
const config = { nodePositions: {} } as never
const baseArgs = {
  token: 't',
  env,
  config,
  simulationRows: [],
  buildingInfo: {} as never,
  runConfig: {} as never,
  onSaved: vi.fn(),
  onUnauthorized: vi.fn(),
  onError: vi.fn(),
}

describe('useEnvironmentAutosave', () => {
  beforeEach(() => {
    vi.useFakeTimers()
    vi.mocked(api.updateEnvironment).mockResolvedValue(env)
  })

  afterEach(() => {
    vi.useRealTimers()
    vi.clearAllMocks()
  })

  it('ignores sizes the canvas measures after load, but saves a real edit', async () => {
    const loaded = extractGridCanvasState({ metadata: null })
    const { rerender } = renderHook((p) => useEnvironmentAutosave(p), {
      initialProps: { ...baseArgs, gridCanvasState: loaded },
    })

    // Canvas measures the buses after its first render.
    rerender({
      ...baseArgs,
      gridCanvasState: { ...loaded, nodeSizes: { mvBus: { width: 720 }, 'lvBus-1': { width: 300 } } },
    })
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2000)
    })
    expect(api.updateEnvironment).not.toHaveBeenCalled()

    // User drags a node.
    rerender({
      ...baseArgs,
      gridCanvasState: {
        ...loaded,
        nodeSizes: { mvBus: { width: 720 }, 'lvBus-1': { width: 300 } },
        nodePositions: { gridSource: { x: 10, y: 20 } },
      },
    })
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2000)
    })
    expect(api.updateEnvironment).toHaveBeenCalledTimes(1)
  })

  it('saves a waiting or failed edit on request, and nothing when all is saved', async () => {
    const loaded = extractGridCanvasState({ metadata: null })
    const { result, rerender } = renderHook((p) => useEnvironmentAutosave(p), {
      initialProps: { ...baseArgs, gridCanvasState: loaded },
    })
    await act(() => result.current.saveNow())
    expect(api.updateEnvironment).not.toHaveBeenCalled()

    vi.mocked(api.updateEnvironment).mockRejectedValueOnce(new Error('away'))
    rerender({ ...baseArgs, gridCanvasState: { ...loaded, nodePositions: { gridSource: { x: 10, y: 20 } } } })
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2000)
    })
    expect(api.updateEnvironment).toHaveBeenCalledTimes(1)

    await act(() => result.current.saveNow())
    expect(api.updateEnvironment).toHaveBeenCalledTimes(2)
    await act(() => result.current.saveNow())
    expect(api.updateEnvironment).toHaveBeenCalledTimes(2)
  })

  it.each([
    ['experiment rows', { simulationRows: [{ id: '1', description: 'More solar' }] as never }],
    ['a switched-off asset', { config: { nodePositions: {}, nodeStates: { pv: { enabled: false } } } as never }],
    ['building details', { buildingInfo: { name: 'School' } as never }],
    ['the run settings', { runConfig: { algorithm: 'Yearly MILP' } as never }],
  ])('saves changed %s by itself, once', async (_, change) => {
    const args = { ...baseArgs, gridCanvasState: extractGridCanvasState({ metadata: null }) }
    const { result, rerender } = renderHook((p) => useEnvironmentAutosave(p), { initialProps: args })
    rerender({ ...args, ...change })
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2000)
    })
    expect(api.updateEnvironment).toHaveBeenCalledTimes(1)

    await act(() => result.current.saveNow())
    expect(api.updateEnvironment).toHaveBeenCalledTimes(1)
  })

  const withRows = (description: string) => ({ simulationRows: [{ id: '1', description }] as never })

  it('reports a failed save once and saves everything with the next change', async () => {
    const args = { ...baseArgs, gridCanvasState: extractGridCanvasState({ metadata: null }) }
    const { rerender } = renderHook((p) => useEnvironmentAutosave(p), { initialProps: args })
    vi.mocked(api.updateEnvironment).mockRejectedValue(new ApiError(500, null))

    for (const description of ['One', 'Two']) {
      rerender({ ...args, ...withRows(description) })
      await act(async () => {
        await vi.advanceTimersByTimeAsync(2000)
      })
    }
    expect(api.updateEnvironment).toHaveBeenCalledTimes(2)
    expect(args.onError).toHaveBeenCalledTimes(1)

    vi.mocked(api.updateEnvironment).mockResolvedValue(env)
    rerender({ ...args, ...withRows('Three') })
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2000)
    })
    expect(api.updateEnvironment).toHaveBeenLastCalledWith(
      't',
      11,
      { metadata: expect.objectContaining({ simulation_rows: [{ id: '1', description: 'Three' }] }) },
      expect.anything(),
    )
  })

  it('sends a waiting change when the page is left', async () => {
    const args = { ...baseArgs, gridCanvasState: extractGridCanvasState({ metadata: null }) }
    const { rerender, unmount } = renderHook((p) => useEnvironmentAutosave(p), { initialProps: args })
    rerender({ ...args, ...withRows('More solar') })
    unmount()
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0)
    })
    expect(api.updateEnvironment).toHaveBeenCalledTimes(1)
  })

  it('keeps which experiments the last run used when other things are saved', async () => {
    const stored = { ...env, metadata: { visualization_run: { selectedIds: ['1'] } } } as unknown as Environment
    const args = { ...baseArgs, env: stored, gridCanvasState: extractGridCanvasState({ metadata: null }) }
    const { rerender } = renderHook((p) => useEnvironmentAutosave(p), { initialProps: args })
    rerender({ ...args, ...withRows('More solar') })
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2000)
    })
    expect(vi.mocked(api.updateEnvironment).mock.calls[0][2].metadata?.visualization_run).toMatchObject({ selectedIds: ['1'] })
  })

  it('does not put old building settings back with a save that waited', async () => {
    const stored = { ...env, metadata: { building_info: { floorArea: 1 } } } as unknown as Environment
    const args = { ...baseArgs, env: stored, gridCanvasState: extractGridCanvasState({ metadata: null }) }
    const { rerender } = renderHook((p) => useEnvironmentAutosave(p), { initialProps: args })
    let land: (value: Environment) => void = () => {}
    vi.mocked(api.updateEnvironment).mockImplementationOnce(() => new Promise((resolve) => (land = resolve)))

    const edited = { ...args, buildingInfo: { floorArea: 2 } as never }
    rerender(edited)
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2000)
    })
    // Another change while the first save is on its way.
    rerender({ ...edited, ...withRows('More solar') })
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2000)
      land(stored)
      await vi.advanceTimersByTimeAsync(0)
    })

    expect(vi.mocked(api.updateEnvironment).mock.calls[1][2].metadata?.building_info).toEqual({ floorArea: 2 })
  })
})
