import { useState } from 'react'
import { act, renderHook } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createBuilding, type Building, type Environment } from '@/lib/api'
import { useGridCanvas } from '@/app/(dashboard)/environments/[id]/hooks/use-grid-canvas'

vi.mock('@/lib/api', () => ({ createBuilding: vi.fn(), updateBuilding: vi.fn() }))

const environment = { id: 12 } as Environment
const existing = { id: 17, name: 'North Office' } as Building
const created = { id: 18, name: 'Building 2', latitude: 51.45, longitude: 5.48 } as Building

function useMapCreation(initial: Building[], env: Environment | null = environment) {
  const [buildings, setBuildings] = useState(initial)
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null)
  const grid = useGridCanvas({
    token: 'test-token', env, buildings, setBuildings, setSelectedNodeId,
    gridCanvasState: null, commitGridCanvasUpdate: vi.fn(), closeNodeMenu: vi.fn(), onError: vi.fn(),
  })
  return { buildings, selectedNodeId, create: grid.handleCreateBuildingOnMap }
}

beforeEach(() => vi.clearAllMocks())

describe('map building creation', () => {
  it.each([{ initial: [] }, { initial: [existing] }])('persists and selects a located building without replacing existing buildings ($initial)', async ({ initial }) => {
    vi.mocked(createBuilding).mockResolvedValue(created)
    const { result } = renderHook(() => useMapCreation(initial))
    await act(async () => { await result.current.create({ latitude: 51.45, longitude: 5.48 }) })
    expect(result.current.buildings).toEqual([...initial, created])
    expect(result.current.selectedNodeId).toBe('building-18')
    expect(createBuilding).toHaveBeenCalledWith('test-token', 12, expect.objectContaining({ latitude: 51.45, longitude: 5.48 }))
  })

  it('keeps the existing map unchanged and exposes a failed save for retry', async () => {
    vi.mocked(createBuilding).mockRejectedValue(new Error('Server unavailable'))
    const { result } = renderHook(() => useMapCreation([existing]))
    await act(async () => { await expect(result.current.create({ latitude: 51.45, longitude: 5.48 })).rejects.toThrow('Server unavailable') })
    expect(result.current.buildings).toEqual([existing])
    expect(result.current.selectedNodeId).toBeNull()
  })

  it('does not create an orphan building before the environment is loaded', async () => {
    const { result } = renderHook(() => useMapCreation([], null))
    await act(async () => { await expect(result.current.create({ latitude: 51.45, longitude: 5.48 })).rejects.toThrow('environment is not ready') })
    expect(createBuilding).not.toHaveBeenCalled()
    expect(result.current.buildings).toEqual([])
  })
})
