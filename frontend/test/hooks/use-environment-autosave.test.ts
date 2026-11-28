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
})
