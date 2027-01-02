import { afterEach, describe, expect, it, vi } from 'vitest'

import { ApiError, apiFetch } from '@/lib/api/core'
import {
  addBuildingToLec,
  createAsset,
  createBuilding,
  createEnvironment,
  createEnvironmentRun,
  createLec,
  deleteAsset,
  deleteBuilding,
  deleteEnvironment,
  deleteLec,
  getAssetParameters,
  getAssets,
  getBuildingAssets,
  getBuildingParameters,
  getBuildings,
  getEnvironment,
  getEnvironmentRun,
  getEnvironments,
  getLecParameters,
  getLecTopologies,
  getLecs,
  getScenarios,
  listEnvironmentRuns,
  removeBuildingFromLec,
  setAssetParameters,
  setBuildingParameters,
  setLecParameters,
  updateBuilding,
  updateEnvironment,
  updateLec,
  updateLecTopologies,
  uploadEnvironmentFile,
  type Asset,
  type Building,
  type Environment,
  type EnvironmentFileUploadResponse,
  type EnvironmentRun,
  type LEC,
  type LECTopologies,
  type Scenario,
  type ScopedParameters,
} from '@/lib/api/environments'

function makeJsonResponse(body: unknown, status = 200, statusText = 'OK'): Response {
  return new Response(status === 204 ? null : JSON.stringify(body), {
    status,
    statusText,
    headers: status === 204 ? undefined : { 'Content-Type': 'application/json' },
  })
}

function stubFetchWith(response: Response): ReturnType<typeof vi.fn> {
  const mockFetch = vi.fn().mockResolvedValue(response)
  vi.stubGlobal('fetch', mockFetch)
  return mockFetch
}

function getCall(mockFetch: ReturnType<typeof vi.fn>, index = 0): {
  url: string
  init: RequestInit
  headers: Record<string, string>
} {
  const call = mockFetch.mock.calls[index]
  expect(call).toBeDefined()
  const [url, init] = call as [string, RequestInit]
  return {
    url,
    init,
    headers: (init.headers ?? {}) as Record<string, string>,
  }
}

const sampleEnvironment: Environment = {
  id: 10,
  name: 'Eindhoven Campus',
  description: 'TU/e district testbed',
  environment_type: 'LEC',
  status: 'DRAFT',
  country: 'NL',
  latitude: 51.4486,
  longitude: 5.4907,
  metadata: null,
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-02T00:00:00Z',
}

const sampleBuilding: Building = {
  id: 21,
  name: 'Flux',
  building_type: 'OFFICE',
  floor_area_m2: 12000,
  num_floors: 9,
  construction_year: 2015,
  height_m: 38,
  latitude: 51.448,
  longitude: 5.492,
  is_energy_hub: true,
  connected_to_network: true,
  heating_demand_kwh_m2_yr: 45,
  cooling_demand_kwh_m2_yr: 25,
  electricity_demand_kwh_m2_yr: 80,
  environment_id: 10,
}

const sampleAsset: Asset = {
  id: 31,
  name: 'Roof PV',
  asset_type: 'PV',
  capacity_kw: 250,
  storage_kwh: null,
  efficiency: 0.21,
  environment_id: 10,
  building_id: 21,
}

const sampleTopologies: LECTopologies = {
  topologies: {
    feeder_a: [
      {
        bus: 1,
        name: 'Bus 1',
        ps_limit_kw: 500,
        ph_limit_kw: 150,
        soc_ini_pct: 50,
        soc_max_pct: 90,
        soc_min_pct: 10,
        pess_limit_kw: 100,
        battery_capacity_kwh: 200,
        e_cycle: 1,
        pess_ramp_kw: 50,
        eff_ch_pct: 94,
        eff_dis_pct: 94,
      },
    ],
  },
}

const sampleLec: LEC = {
  id: 41,
  name: 'North Cluster',
  description: 'Shared BESS feeder',
  transformer_capacity_kw: 1000,
  topologies: sampleTopologies.topologies,
  environment_id: 10,
  building_ids: [21],
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-02T00:00:00Z',
}

const sampleScenario: Scenario = {
  id: 51,
  name: 'Baseline 2026',
  environment_id: 10,
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-02T00:00:00Z',
}

const sampleRun: EnvironmentRun = {
  id: 61,
  environment_id: 10,
  status: 'QUEUED',
  algorithm: 'milp',
  selected_simulation_ids: ['sim-1'],
  input_metadata_snapshot: { horizon_hours: 24 },
  result_summary: null,
  error_message: null,
  celery_task_id: 'celery-1',
  started_at: null,
  completed_at: null,
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-02T00:00:00Z',
}

describe('frontend/lib/api/environments.ts', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
    vi.restoreAllMocks()
  })

  describe('Environment CRUD and file upload', () => {
    it('getEnvironments GETs /api/v1/environments with auth and no-store cache', async () => {
      const mockFetch = stubFetchWith(makeJsonResponse([sampleEnvironment]))

      const result = await getEnvironments('tok-env')

      expect(result).toEqual([sampleEnvironment])
      const { url, init, headers } = getCall(mockFetch)
      expect(url).toBe('/api/v1/environments?skip=0&limit=100')
      expect(init.method).toBeUndefined()
      expect(init.cache).toBe('no-store')
      expect(init.credentials).toBe('omit')
      expect(headers.Authorization).toBe('Bearer tok-env')
      expect(headers['Content-Type']).toBe('application/json')
      expect(headers['X-Workspace-ID']).toBeUndefined()
    })

    it('getEnvironment GETs /api/v1/environments/:id', async () => {
      const mockFetch = stubFetchWith(makeJsonResponse(sampleEnvironment))

      const result = await getEnvironment('tok-env', 10)

      expect(result).toEqual(sampleEnvironment)
      const { url, init, headers } = getCall(mockFetch)
      expect(url).toBe('/api/v1/environments/10')
      expect(init.cache).toBe('no-store')
      expect(headers.Authorization).toBe('Bearer tok-env')
    })

    it('createEnvironment POSTs JSON body to /api/v1/environments', async () => {
      const mockFetch = stubFetchWith(makeJsonResponse(sampleEnvironment, 201))
      const payload = {
        name: 'Eindhoven Campus',
        description: 'TU/e district testbed',
        environment_type: 'LEC' as const,
        country: 'NL',
        latitude: 51.4486,
        longitude: 5.4907,
      }

      const result = await createEnvironment('tok-create', payload)

      expect(result).toEqual(sampleEnvironment)
      const { url, init, headers } = getCall(mockFetch)
      expect(url).toBe('/api/v1/environments')
      expect(init.method).toBe('POST')
      expect(JSON.parse(init.body as string)).toEqual(payload)
      expect(headers.Authorization).toBe('Bearer tok-create')
    })

    it('updateEnvironment PATCHes /api/v1/environments/:id', async () => {
      const updated: Environment = { ...sampleEnvironment, status: 'PUBLISHED' }
      const mockFetch = stubFetchWith(makeJsonResponse(updated))

      const result = await updateEnvironment('tok-patch', 10, { status: 'PUBLISHED' })

      expect(result.status).toBe('PUBLISHED')
      const { url, init, headers } = getCall(mockFetch)
      expect(url).toBe('/api/v1/environments/10')
      expect(init.method).toBe('PATCH')
      expect(JSON.parse(init.body as string)).toEqual({ status: 'PUBLISHED' })
      expect(headers.Authorization).toBe('Bearer tok-patch')
    })

    it('deleteEnvironment DELETEs /api/v1/environments/:id and returns null on 204', async () => {
      const mockFetch = stubFetchWith(makeJsonResponse(null, 204))

      const result = await deleteEnvironment('tok-del', 10)

      expect(result).toBeNull()
      const { url, init, headers } = getCall(mockFetch)
      expect(url).toBe('/api/v1/environments/10')
      expect(init.method).toBe('DELETE')
      expect(headers.Authorization).toBe('Bearer tok-del')
    })

    it('uploadEnvironmentFile POSTs FormData without Content-Type and encodes category segment', async () => {
      const uploadResponse: EnvironmentFileUploadResponse = {
        fileName: 'building-params.csv',
        filePath: '/uploads/10/building-params.csv',
        uploadedAt: '2026-01-03T12:00:00Z',
      }
      const mockFetch = stubFetchWith(makeJsonResponse(uploadResponse))
      const file = new File(['id,area\n1,120\n'], 'building-params.csv', { type: 'text/csv' })

      const result = await uploadEnvironmentFile('tok-up', 10, 'building-parameters', file)

      expect(result).toEqual(uploadResponse)
      const { url, init, headers } = getCall(mockFetch)
      expect(url).toBe('/api/v1/environments/10/files/building-parameters')
      expect(init.method).toBe('POST')
      expect(headers.Authorization).toBe('Bearer tok-up')
      expect(headers['Content-Type']).toBeUndefined()
      expect(init.body).toBeInstanceOf(FormData)
      expect((init.body as FormData).get('file')).toBe(file)
    })

    it('uploadEnvironmentFile URL-encodes unsafe runtime category values', async () => {
      const mockFetch = stubFetchWith(
        makeJsonResponse({ fileName: 'x.csv', filePath: '/x.csv', uploadedAt: '2026-01-01T00:00:00Z' }),
      )
      const file = new File(['a,b\n1,2\n'], 'x.csv', { type: 'text/csv' })
      const unsafeCategory = '../pv?overwrite=true' as 'demand' | 'pv' | 'building-parameters'

      await uploadEnvironmentFile('tok-up', 10, unsafeCategory, file)

      const { url } = getCall(mockFetch)
      expect(url).toBe('/api/v1/environments/10/files/..%2Fpv%3Foverwrite%3Dtrue')
    })
  })

  describe('Building CRUD', () => {
    it('getBuildings GETs /api/v1/environments/:envId/buildings', async () => {
      const mockFetch = stubFetchWith(makeJsonResponse([sampleBuilding]))

      const result = await getBuildings('tok-b', 10)

      expect(result).toEqual([sampleBuilding])
      const { url, init, headers } = getCall(mockFetch)
      expect(url).toBe('/api/v1/environments/10/buildings?skip=0&limit=100')
      expect(init.cache).toBe('no-store')
      expect(headers.Authorization).toBe('Bearer tok-b')
    })

    it('getBuildings reads every page', async () => {
      const buildings = Array.from({ length: 230 }, (_, id) => ({ ...sampleBuilding, id }))
      const mockFetch = vi.fn((url: string) => {
        const query = new URL(url, 'http://localhost').searchParams
        const skip = Number(query.get('skip'))
        return Promise.resolve(makeJsonResponse(buildings.slice(skip, skip + Number(query.get('limit')))))
      })
      vi.stubGlobal('fetch', mockFetch)

      expect(await getBuildings('tok-b', 10)).toEqual(buildings)
      expect(mockFetch).toHaveBeenCalledTimes(3)
    })

    it('createBuilding POSTs to /api/v1/environments/:envId/buildings', async () => {
      const mockFetch = stubFetchWith(makeJsonResponse(sampleBuilding, 201))
      const payload = {
        name: 'Flux',
        building_type: 'OFFICE',
        floor_area_m2: 12000,
        connected_to_network: true,
        latitude: 51.448,
        longitude: 5.492,
      }

      const result = await createBuilding('tok-b', 10, payload)

      expect(result).toEqual(sampleBuilding)
      const { url, init } = getCall(mockFetch)
      expect(url).toBe('/api/v1/environments/10/buildings')
      expect(init.method).toBe('POST')
      expect(JSON.parse(init.body as string)).toEqual(payload)
    })

    it('updateBuilding PATCHes /api/v1/buildings/:buildingId', async () => {
      const mockFetch = stubFetchWith(makeJsonResponse({ ...sampleBuilding, floor_area_m2: 15000 }))

      const result = await updateBuilding('tok-b', 21, { floor_area_m2: 15000, is_energy_hub: false })

      expect(result.floor_area_m2).toBe(15000)
      const { url, init } = getCall(mockFetch)
      expect(url).toBe('/api/v1/buildings/21')
      expect(init.method).toBe('PATCH')
      expect(JSON.parse(init.body as string)).toEqual({ floor_area_m2: 15000, is_energy_hub: false })
    })

    it('deleteBuilding DELETEs /api/v1/buildings/:buildingId and returns null on 204', async () => {
      const mockFetch = stubFetchWith(makeJsonResponse(null, 204))

      const result = await deleteBuilding('tok-b', 21)

      expect(result).toBeNull()
      const { url, init } = getCall(mockFetch)
      expect(url).toBe('/api/v1/buildings/21')
      expect(init.method).toBe('DELETE')
    })
  })

  describe('Asset CRUD', () => {
    it('getAssets GETs /api/v1/environments/:envId/assets', async () => {
      const mockFetch = stubFetchWith(makeJsonResponse([sampleAsset]))

      const result = await getAssets('tok-a', 10)

      expect(result).toEqual([sampleAsset])
      const { url, init } = getCall(mockFetch)
      expect(url).toBe('/api/v1/environments/10/assets?skip=0&limit=100')
      expect(init.cache).toBe('no-store')
    })

    it('getBuildingAssets GETs /api/v1/assets?building_id=:buildingId', async () => {
      const mockFetch = stubFetchWith(makeJsonResponse([sampleAsset]))

      const result = await getBuildingAssets('tok-a', 21)

      expect(result).toEqual([sampleAsset])
      const { url, init } = getCall(mockFetch)
      expect(url).toBe('/api/v1/assets?building_id=21&skip=0&limit=100')
      expect(init.cache).toBe('no-store')
    })

    it('createAsset POSTs JSON body to /api/v1/assets', async () => {
      const mockFetch = stubFetchWith(makeJsonResponse(sampleAsset, 201))
      const payload = {
        name: 'Roof PV',
        asset_type: 'PV',
        capacity_kw: 250,
        efficiency: 0.21,
        building_id: 21,
      }

      const result = await createAsset('tok-a', payload)

      expect(result).toEqual(sampleAsset)
      const { url, init } = getCall(mockFetch)
      expect(url).toBe('/api/v1/assets')
      expect(init.method).toBe('POST')
      expect(JSON.parse(init.body as string)).toEqual(payload)
    })

    it('deleteAsset DELETEs /api/v1/assets/:assetId and returns null on 204', async () => {
      const mockFetch = stubFetchWith(makeJsonResponse(null, 204))

      const result = await deleteAsset('tok-a', 31)

      expect(result).toBeNull()
      const { url, init } = getCall(mockFetch)
      expect(url).toBe('/api/v1/assets/31')
      expect(init.method).toBe('DELETE')
    })
  })

  describe('LEC CRUD, membership, and topologies', () => {
    it('getLecs GETs /api/v1/environments/:envId/lecs', async () => {
      const mockFetch = stubFetchWith(makeJsonResponse([sampleLec]))

      const result = await getLecs('tok-l', 10)

      expect(result).toEqual([sampleLec])
      const { url, init } = getCall(mockFetch)
      expect(url).toBe('/api/v1/environments/10/lecs')
      expect(init.cache).toBe('no-store')
    })

    it('createLec POSTs to /api/v1/environments/:envId/lecs', async () => {
      const mockFetch = stubFetchWith(makeJsonResponse(sampleLec, 201))
      const payload = {
        name: 'North Cluster',
        description: 'Shared BESS feeder',
        transformer_capacity_kw: 1000,
      }

      const result = await createLec('tok-l', 10, payload)

      expect(result).toEqual(sampleLec)
      const { url, init } = getCall(mockFetch)
      expect(url).toBe('/api/v1/environments/10/lecs')
      expect(init.method).toBe('POST')
      expect(JSON.parse(init.body as string)).toEqual(payload)
    })

    it('updateLec PATCHes /api/v1/lecs/:lecId', async () => {
      const mockFetch = stubFetchWith(makeJsonResponse({ ...sampleLec, transformer_capacity_kw: 1200 }))

      const result = await updateLec('tok-l', 41, { transformer_capacity_kw: 1200 })

      expect(result.transformer_capacity_kw).toBe(1200)
      const { url, init } = getCall(mockFetch)
      expect(url).toBe('/api/v1/lecs/41')
      expect(init.method).toBe('PATCH')
      expect(JSON.parse(init.body as string)).toEqual({ transformer_capacity_kw: 1200 })
    })

    it('deleteLec DELETEs /api/v1/lecs/:lecId and returns null on 204', async () => {
      const mockFetch = stubFetchWith(makeJsonResponse(null, 204))

      const result = await deleteLec('tok-l', 41)

      expect(result).toBeNull()
      const { url, init } = getCall(mockFetch)
      expect(url).toBe('/api/v1/lecs/41')
      expect(init.method).toBe('DELETE')
    })

    it('addBuildingToLec POSTs building_id to /api/v1/lecs/:lecId/buildings', async () => {
      const mockFetch = stubFetchWith(makeJsonResponse(sampleLec))

      const result = await addBuildingToLec('tok-l', 41, 21)

      expect(result).toEqual(sampleLec)
      const { url, init } = getCall(mockFetch)
      expect(url).toBe('/api/v1/lecs/41/buildings')
      expect(init.method).toBe('POST')
      expect(JSON.parse(init.body as string)).toEqual({ building_id: 21 })
    })

    it('removeBuildingFromLec DELETEs /api/v1/lecs/:lecId/buildings/:buildingId', async () => {
      const mockFetch = stubFetchWith(makeJsonResponse({ ...sampleLec, building_ids: [] }))

      const result = await removeBuildingFromLec('tok-l', 41, 21)

      expect(result.building_ids).toEqual([])
      const { url, init } = getCall(mockFetch)
      expect(url).toBe('/api/v1/lecs/41/buildings/21')
      expect(init.method).toBe('DELETE')
    })

    it('getLecTopologies GETs /api/v1/lecs/:lecId/topologies', async () => {
      const mockFetch = stubFetchWith(makeJsonResponse(sampleTopologies))

      const result = await getLecTopologies('tok-l', 41)

      expect(result).toEqual(sampleTopologies)
      const { url, init } = getCall(mockFetch)
      expect(url).toBe('/api/v1/lecs/41/topologies')
      expect(init.cache).toBe('no-store')
    })

    it('updateLecTopologies PUTs topologies to /api/v1/lecs/:lecId/topologies', async () => {
      const mockFetch = stubFetchWith(makeJsonResponse(sampleTopologies))

      const result = await updateLecTopologies('tok-l', 41, sampleTopologies)

      expect(result).toEqual(sampleTopologies)
      const { url, init } = getCall(mockFetch)
      expect(url).toBe('/api/v1/lecs/41/topologies')
      expect(init.method).toBe('PUT')
      expect(JSON.parse(init.body as string)).toEqual(sampleTopologies)
    })
  })

  describe('Scenarios, runs, and scoped parameters', () => {
    it('getScenarios GETs /api/v1/environments/:envId/scenarios', async () => {
      const mockFetch = stubFetchWith(makeJsonResponse([sampleScenario]))

      const result = await getScenarios('tok-s', 10)

      expect(result).toEqual([sampleScenario])
      const { url, init } = getCall(mockFetch)
      expect(url).toBe('/api/v1/environments/10/scenarios')
      expect(init.cache).toBe('no-store')
    })

    it('createEnvironmentRun, getEnvironmentRun, and listEnvironmentRuns hit expected run routes', async () => {
      const createMock = stubFetchWith(makeJsonResponse(sampleRun, 201))
      const runPayload = {
        algorithm: 'milp',
        selected_simulation_ids: ['sim-1'],
        input_metadata_snapshot: { horizon_hours: 24 },
        status: 'PENDING' as const,
      }
      const created = await createEnvironmentRun('tok-r', 10, runPayload)
      expect(created).toEqual(sampleRun)
      const createCall = getCall(createMock)
      expect(createCall.url).toBe('/api/v1/environments/10/runs')
      expect(createCall.init.method).toBe('POST')
      expect(JSON.parse(createCall.init.body as string)).toEqual(runPayload)

      const getMock = stubFetchWith(makeJsonResponse(sampleRun))
      const fetched = await getEnvironmentRun('tok-r', 10, 61)
      expect(fetched).toEqual(sampleRun)
      const getRunCall = getCall(getMock)
      expect(getRunCall.url).toBe('/api/v1/environments/10/runs/61')
      expect(getRunCall.init.cache).toBe('no-store')

      const listMock = stubFetchWith(makeJsonResponse([sampleRun]))
      const listed = await listEnvironmentRuns('tok-r', 10)
      expect(listed).toEqual([sampleRun])
      const listCall = getCall(listMock)
      expect(listCall.url).toBe('/api/v1/environments/10/runs?skip=0&limit=100')
      expect(listCall.init.cache).toBe('no-store')
    })

    it('gets and sets LEC, building, and asset scoped parameters', async () => {
      const scoped: ScopedParameters = { parameters: { 'bess.soc_min': 0.15, 'bess.soc_max': 0.9 } }

      const lecGetMock = stubFetchWith(makeJsonResponse(scoped))
      expect(await getLecParameters('tok-p', 41)).toEqual(scoped)
      expect(getCall(lecGetMock).url).toBe('/api/v1/lecs/41/parameters')
      expect(getCall(lecGetMock).init.cache).toBe('no-store')

      const lecSetMock = stubFetchWith(makeJsonResponse(scoped))
      expect(await setLecParameters('tok-p', 41, scoped.parameters)).toEqual(scoped)
      expect(getCall(lecSetMock).url).toBe('/api/v1/lecs/41/parameters')
      expect(getCall(lecSetMock).init.method).toBe('PUT')
      expect(JSON.parse(getCall(lecSetMock).init.body as string)).toEqual(scoped)

      const bldGetMock = stubFetchWith(makeJsonResponse(scoped))
      expect(await getBuildingParameters('tok-p', 21)).toEqual(scoped)
      expect(getCall(bldGetMock).url).toBe('/api/v1/buildings/21/parameters')
      expect(getCall(bldGetMock).init.cache).toBe('no-store')

      const bldSetMock = stubFetchWith(makeJsonResponse(scoped))
      expect(await setBuildingParameters('tok-p', 21, scoped.parameters)).toEqual(scoped)
      expect(getCall(bldSetMock).url).toBe('/api/v1/buildings/21/parameters')
      expect(getCall(bldSetMock).init.method).toBe('PUT')
      expect(JSON.parse(getCall(bldSetMock).init.body as string)).toEqual(scoped)

      const assetGetMock = stubFetchWith(makeJsonResponse(scoped))
      expect(await getAssetParameters('tok-p', 31)).toEqual(scoped)
      expect(getCall(assetGetMock).url).toBe('/api/v1/assets/31/parameters')
      expect(getCall(assetGetMock).init.cache).toBe('no-store')

      const assetSetMock = stubFetchWith(makeJsonResponse(scoped))
      expect(await setAssetParameters('tok-p', 31, scoped.parameters)).toEqual(scoped)
      expect(getCall(assetSetMock).url).toBe('/api/v1/assets/31/parameters')
      expect(getCall(assetSetMock).init.method).toBe('PUT')
      expect(JSON.parse(getCall(assetSetMock).init.body as string)).toEqual(scoped)
    })
  })

  describe('Header propagation and ApiError handling', () => {
    it('attaches both Authorization and X-Workspace-ID headers when workspaceId is passed to apiFetch', async () => {
      const mockFetch = stubFetchWith(makeJsonResponse([sampleEnvironment]))

      await apiFetch<Environment[]>('/environments', { token: 'tok-ws', workspaceId: 77 })

      const { url, headers } = getCall(mockFetch)
      expect(url).toBe('/api/v1/environments')
      expect(headers.Authorization).toBe('Bearer tok-ws')
      expect(headers['X-Workspace-ID']).toBe('77')
    })

    it('propagates ApiError with FastAPI detail message on 4xx/5xx responses', async () => {
      stubFetchWith(makeJsonResponse({ detail: 'Environment not found' }, 404, 'Not Found'))

      await expect(getEnvironment('tok-err', 999)).rejects.toSatisfy((err: unknown) => {
        expect(err).toBeInstanceOf(ApiError)
        const apiErr = err as ApiError
        expect(apiErr.status).toBe(404)
        expect(apiErr.message).toBe('Environment not found')
        expect(apiErr.body).toEqual({ detail: 'Environment not found' })
        return true
      })
    })

    it('falls back to statusText in ApiError when error body is not JSON', async () => {
      stubFetchWith(new Response('Bad Gateway', { status: 502, statusText: 'Bad Gateway' }))

      await expect(deleteEnvironment('tok-err', 10)).rejects.toSatisfy((err: unknown) => {
        expect(err).toBeInstanceOf(ApiError)
        const apiErr = err as ApiError
        expect(apiErr.status).toBe(502)
        expect(apiErr.message).toBe('Bad Gateway')
        expect(apiErr.body).toEqual({ detail: 'Bad Gateway' })
        return true
      })
    })
  })
})
