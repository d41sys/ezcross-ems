import { useState } from 'react'
import { act, renderHook } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createBuilding, type Building, type Environment } from '@/lib/api'
import { buildGridCanvasPositions } from '@/components/energy-system/flow-builders'
import { extractGridCanvasState, type GridCanvasState } from '@/lib/environment-metadata'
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

describe('diagram changes', () => {
  const offices = [17, 18, 19].map((id) => ({ id, name: `Office ${id}`, building_type: 'OFFICE' }) as Building)
  const ids = offices.map((building) => `building-${building.id}`)

  function useDiagram(initial: GridCanvasState, onError: (message: string) => void) {
    const [state, setState] = useState(initial)
    const grid = useGridCanvas({
      token: 'test-token', env: environment, buildings: offices, setBuildings: vi.fn(), setSelectedNodeId: vi.fn(),
      gridCanvasState: state, commitGridCanvasUpdate: setState, closeNodeMenu: vi.fn(), onError,
    })
    return { state, grid }
  }

  it.each([
    ['nothing was dragged yet', {}],
    ['every node has a dragged place', { 'building-17': { x: 0, y: 0 }, 'building-18': { x: 10, y: 300 }, 'building-19': { x: 900, y: 40 } }],
  ])('arranges the selected buildings in a grid when %s', (_, nodePositions) => {
    const initial = { ...extractGridCanvasState({ metadata: null }), nodePositions }
    const { result } = renderHook(() => useDiagram(initial, vi.fn()))
    act(() => result.current.grid.handleArrangeNodes(ids, 'arrange-grid'))

    const [first, second, third] = ids.map((id) => buildGridCanvasPositions(offices, result.current.state)[id])
    expect(second).toEqual({ x: first.x + 120, y: first.y })
    expect(third).toEqual({ x: first.x, y: first.y + 120 })
  })

  it('says so when a dropped building could not be created', async () => {
    vi.mocked(createBuilding).mockRejectedValue(new Error('offline'))
    const onError = vi.fn()
    const { result } = renderHook(() => useDiagram(extractGridCanvasState({ metadata: null }), onError))
    await act(() => result.current.grid.handleDropNode('building', { x: 1, y: 2 }))
    expect(onError).toHaveBeenCalledWith('Could not create building. Please try again.')
  })
})
