import type { Asset, Building } from '@/lib/api/environments'
import type { BuildingProfileKind, BuildingProfileSummary } from '@/lib/api/comparisons'
import type { Dataset } from '@/lib/api/datasets'
import type { BuildingInfoState } from '@/types/environment-metadata'

export const ENV_ID = 12

export function makeBuilding(id: number, name: string, building_type: string, floor_area_m2: number, extra: Partial<Building> = {}): Building {
  return {
    id,
    name,
    building_type,
    floor_area_m2,
    num_floors: 5,
    construction_year: 1998,
    height_m: 16,
    latitude: 52.4003,
    longitude: 4.9205,
    is_energy_hub: false,
    connected_to_network: true,
    heating_demand_kwh_m2_yr: 85,
    cooling_demand_kwh_m2_yr: 6,
    electricity_demand_kwh_m2_yr: 42,
    environment_id: ENV_ID,
    ...extra,
  }
}

export const residentialBlock = makeBuilding(3, 'Residential block A — Buiksloterham', 'RESIDENTIAL', 6400, { is_energy_hub: true })

export function asset(id: number, asset_type: string, name: string, capacity_kw: number, building_id: number, extra: Partial<Asset> = {}): Asset {
  return { id, name, asset_type, capacity_kw, storage_kwh: null, efficiency: null, environment_id: ENV_ID, building_id, ...extra }
}

export const residentialAssets: Asset[] = [
  asset(101, 'SOLAR_PV', 'Rooftop PV', 180, 3, { efficiency: 0.21 }),
  asset(102, 'BATTERY', 'Community BESS', 250, 3, { storage_kwh: 500, efficiency: 0.95 }),
  asset(103, 'HEAT_PUMP', 'Air-source heat pump', 120, 3, { efficiency: 0.35 }),
]

export const assetParameters = {
  parameters: {
    'assets.capacity_kw': 180,
    'assets.storage_kwh': 500,
    'assets.cycle_limit_per_day': 2,
    'assets.initial_soc': 50,
    'assets.soc_max': 95,
    'assets.soc_min': 10,
    'assets.battery_rate': 250,
    'assets.charge_efficiency': 96,
    'assets.discharge_efficiency': 96,
  },
}

export const buildingProfiles: BuildingProfileSummary[] = [
  { kind: 'demand', year: 2025, row_count: 8_760 },
  { kind: 'pv', year: 2025, row_count: 8_760 },
]

export const buildingInfo: BuildingInfoState = {
  name: 'Residential block A',
  groupBuildingId: '3',
  address: 'Buiksloterweg 12\n1031 CC Amsterdam',
  useThermalDemand: true,
  parameterFileName: 'block-a-envelope.json',
  weatherAddress: 'KNMI 240 Schiphol',
  retrofitPackage: 'Basic',
  retrofitParameters: '3.5,0.13,1.4,0.6',
}


function dataset(id: number, name: string, category: Dataset['category'], row_count: number): Dataset {
  return {
    id,
    name,
    description: null,
    file_type: 'CSV',
    category,
    file_size_bytes: row_count * 24,
    row_count,
    metadata_: { resolution_minutes: 15 },
    tags: [],
    uploaded_by: 1,
    created_at: '2026-05-02T09:00:00Z',
    updated_at: '2026-05-02T09:00:00Z',
  }
}

const profileDatasets: Dataset[] = [
  dataset(21, 'Block A smart-meter load 2025', 'DEMAND', 35_040),
  dataset(22, 'Buiksloterham feeder demand 2024', 'DEMAND', 8_760),
  dataset(23, 'Rooftop PV measured output 2025', 'PV', 35_040),
  dataset(24, 'EPEX day-ahead 2025', 'TARIFF', 8_760),
]

/**
 * Mock API for BuildingDetailDialog backed by an in-memory asset list: adding
 * (POST /assets) and removing (DELETE /assets/:id) change what the building
 * returns, so add → edit → remove works end to end in Storybook. Profile
 * uploads (a file, or a downloaded dataset) are stored per year like the
 * backend, taking the year from the file name. First matching key wins, so
 * `/parameters` precedes the `/assets` routes and `/download` precedes `/datasets`.
 */
export function createBuildingMockApi(
  initialAssets: readonly Asset[],
  { onProfileUpload }: { onProfileUpload?: (kind: BuildingProfileKind, fileName: string) => void } = {}
) {
  let assets = [...initialAssets]
  let profiles = [...buildingProfiles]
  let nextId = 900
  // Seeded assets carry the stored fixture parameters; new ones start empty (the dialog falls back to the asset's own figures).
  const parameters: Record<number, Record<string, unknown>> = Object.fromEntries(initialAssets.map((a) => [a.id, assetParameters.parameters]))
  return {
    '/parameters': (url: string, init?: RequestInit) => {
      const id = Number(url.split('/assets/')[1]?.split('/')[0])
      if (init?.method === 'PUT') parameters[id] = JSON.parse(String(init.body)).parameters
      return { parameters: parameters[id] ?? {} }
    },
    '/assets?building_id': () => assets,
    '/assets': (url: string, init?: RequestInit) => {
      if (init?.method === 'POST') {
        const body = JSON.parse(String(init.body)) as Omit<Asset, 'id' | 'environment_id'>
        const created = asset(nextId++, body.asset_type, body.name, body.capacity_kw, body.building_id ?? 0, {
          storage_kwh: body.storage_kwh ?? null,
          efficiency: body.efficiency ?? null,
        })
        assets = [...assets, created]
        // Like the backend's config defaults: a new battery gets a usable operating window.
        if (created.asset_type === 'BATTERY') {
          parameters[created.id] = {
            'assets.storage_kwh': created.storage_kwh,
            'assets.cycle_limit_per_day': 1,
            'assets.battery_use': 100,
            'assets.initial_soc': 50,
            'assets.soc_max': 95,
            'assets.soc_min': 10,
            'assets.end_soc': 50,
            'assets.battery_rate': created.capacity_kw,
            'assets.charge_efficiency': 95,
            'assets.discharge_efficiency': 95,
          }
        }
        return created
      }
      if (init?.method === 'DELETE') {
        const id = Number(url.split('/assets/')[1])
        assets = assets.filter((a) => a.id !== id)
        return { status: 204, body: null }
      }
      return assets
    },
    // Forecast runs: the algorithm list the Forecast source offers (no forecast has been run yet).
    '/model-catalog': {
      engines: [],
      auto: { candidates: ['seasonal_naive'] },
      models: [
        {
          id: 'seasonal_naive',
          engine_id: 'statistical',
          name: 'Seasonal naive',
          description: 'Repeats the same hour of the previous week.',
          available: true,
          unavailable_reason: null,
          supports_quantiles: false,
          lookback: null,
          params: [],
          required_covariates: [],
          training_period: null,
        },
      ],
    },
    '/forecast-tasks': [],
    '/download': 'timestamp,value\n2025-01-01 00:00,41.2\n',
    '/datasets': profileDatasets,
    '/profiles': (url: string, init?: RequestInit) => {
      if (init?.method !== 'POST') return profiles
      const kind: BuildingProfileKind = url.endsWith('/pv') ? 'pv' : 'demand'
      const file = (init.body as FormData).get('file') as File
      const year = Number(file.name.match(/20\d\d/)?.[0] ?? 2025)
      onProfileUpload?.(kind, file.name)
      profiles = [...profiles.filter((p) => p.kind !== kind || p.year !== year), { kind, year, row_count: 8_760 }]
      return { status: 201, body: { kind, year, row_count: 8_760, preview: [] } }
    },
  }
}

/** Mock API for BuildingDetailDialog (environment metadata is left unmatched → falls back to null). */
export const buildingDialogMockApi = createBuildingMockApi(residentialAssets)
