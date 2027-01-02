import { useState } from 'react'
import { act, renderHook } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createAsset, createBuilding, updateEnvironment, type Asset, type Building, type Environment } from '@/lib/api'
import { extractGridCanvasState } from '@/lib/environment-metadata'
import { useSpatialTemplates } from '@/app/(dashboard)/environments/[id]/hooks/use-spatial-templates'

vi.mock('@/lib/api', () => ({
  createAsset: vi.fn(),
  createBuilding: vi.fn(),
  updateBuilding: vi.fn(),
  updateEnvironment: vi.fn(),
  setBuildingParameters: vi.fn(),
}))

const offices = [17, 18].map((id) => ({ id, name: `Office ${id}`, building_type: 'OFFICE' }) as Building)
const panels = { id: 5, building_id: 17, asset_type: 'SOLAR_PV', capacity_kw: 40, storage_kwh: null } as Asset
const onError = vi.fn()

function useEditor() {
  const [env, setEnv] = useState<Environment | null>({ id: 12, metadata: null } as Environment)
  const [buildings, setBuildings] = useState(offices)
  const [assets, setAssets] = useState([panels])
  const [state, setState] = useState({
    ...extractGridCanvasState({ metadata: null }),
    customEdges: [{ id: 'custom-a', source: 'building-17', sourceHandle: 'bottom', target: 'building-18', targetHandle: 'top' }],
  })
  const templates = useSpatialTemplates({
    token: 't', env, buildings, assets, gridCanvasState: state,
    setEnv, setBuildings, setAssets, commitGridCanvasUpdate: setState, onError,
  })
  return { templates, buildings, assets, state }
}

function save(result: { current: ReturnType<typeof useEditor> }) {
  act(() => result.current.templates.requestSaveTemplate(['transformer-0', 'building-17', 'building-18']))
  return act(async () => result.current.templates.confirmSaveTemplate('Two offices'))
}

beforeEach(() => {
  vi.clearAllMocks()
  vi.mocked(updateEnvironment).mockResolvedValue({} as Environment)
  let id = 30
  vi.mocked(createBuilding).mockImplementation(async (_token, _env, data) => ({ ...data, id: id++ }) as Building)
  vi.mocked(createAsset).mockImplementation(async (_token, data) => ({ ...data, id: 90 }) as Asset)
})

describe('spatial templates', () => {
  it('brings back the buildings apart, with their assets and connections', async () => {
    const { result } = renderHook(useEditor)
    await save(result)
    await act(() => result.current.templates.applyTemplate(result.current.templates.savedTemplates[0]))

    expect(createAsset).toHaveBeenCalledExactlyOnceWith(
      't',
      expect.objectContaining({ asset_type: 'SOLAR_PV', capacity_kw: 40, building_id: 30 }),
    )
    expect(result.current.assets).toHaveLength(2)
    expect(result.current.state.customEdges.at(-1)).toMatchObject({ source: 'building-30', target: 'building-31' })
    const { buildingNodePositions } = result.current.state
    expect(buildingNodePositions['building-30']).not.toEqual(buildingNodePositions['building-31'])
    expect(onError).not.toHaveBeenCalled()
  })

  it('shows the buildings that were created when another one fails, and says so', async () => {
    const { result } = renderHook(useEditor)
    await save(result)
    vi.mocked(createBuilding).mockRejectedValueOnce(new Error('offline'))
    await act(() => result.current.templates.applyTemplate(result.current.templates.savedTemplates[0]))

    expect(result.current.buildings).toHaveLength(3)
    expect(onError).toHaveBeenCalledTimes(1)
  })

  it('does not keep a template in the list that could not be saved', async () => {
    vi.mocked(updateEnvironment).mockRejectedValue(new Error('offline'))
    const { result } = renderHook(useEditor)
    await save(result)

    expect(result.current.templates.savedTemplates).toEqual([])
    expect(onError).toHaveBeenCalledWith('Could not save the template. Please try again.')
  })
})
