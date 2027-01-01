import { renderHook, act } from '@testing-library/react'
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'

import { useEnvironmentAutosave } from '@/app/(dashboard)/environments/[id]/hooks/use-environment-autosave'
import { extractGridCanvasState } from '@/lib/environment-metadata'
import type { Environment } from '@/lib/api'

vi.mock('@/lib/api', () => ({
  ApiError: class ApiError extends Error {
    status = 0
  },
  updateEnvironment: vi.fn(),
}))

import * as api from '@/lib/api'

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
  ])('writes changed %s on request, once, though they start no autosave', async (_, change) => {
    const args = { ...baseArgs, gridCanvasState: extractGridCanvasState({ metadata: null }) }
    const { result, rerender } = renderHook((p) => useEnvironmentAutosave(p), { initialProps: args })
    rerender({ ...args, ...change })
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2000)
    })
    expect(api.updateEnvironment).not.toHaveBeenCalled()

    await act(() => result.current.saveNow())
    await act(() => result.current.saveNow())
    expect(api.updateEnvironment).toHaveBeenCalledTimes(1)
  })
})
