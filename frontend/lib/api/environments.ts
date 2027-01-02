import { apiFetch, apiFetchAll } from '@/lib/api/core'
import type {
  EnvironmentSimulationCreate,
  EnvironmentCopy,
  EnvironmentSimulationResponse,
  SimulationResponse,
} from '@/lib/api/generated/contract'
import type { EnvironmentMetadata } from '@/lib/environment-metadata'

export interface Environment {
  id: number
  name: string
  description: string | null
  environment_type: 'BUILDING' | 'LEC' | 'GRID_NETWORK'
  status: 'DRAFT' | 'PUBLISHED'
  country: string
  latitude: number | null
  longitude: number | null
  metadata: EnvironmentMetadata | null
  /** Only the list of environments has it. A new one has no experiments. */
  experiment_count?: number
  created_at: string
  updated_at: string
}

export interface EnvironmentCreate {
  name: string
  description?: string | null
  environment_type: 'BUILDING' | 'LEC' | 'GRID_NETWORK'
  country: string
  latitude?: number | null
  longitude?: number | null
}

export interface EnvironmentUpdate {
  name?: string
  description?: string | null
  status?: 'DRAFT' | 'PUBLISHED'
  country?: string
  latitude?: number | null
  longitude?: number | null
  metadata?: EnvironmentMetadata | null
}

export interface EnvironmentFileUploadResponse {
  fileName: string
  filePath: string
  uploadedAt: string
}

// ─── Environment API ────────────────────────────────────────────────────────

export function getEnvironments(token: string): Promise<Environment[]> {
  return apiFetchAll<Environment>('/environments', { token, cache: 'no-store' })
}

/** A new environment with its own copy of the site and its inputs; results stay with the original. */
export function copyEnvironment(token: string, id: number, name: string): Promise<Environment> {
  return apiFetch<Environment>(`/environments/${id}/copy`, {
    method: 'POST',
    token,
    body: JSON.stringify({ name } satisfies EnvironmentCopy),
  })
}

export function getEnvironment(token: string, id: number): Promise<Environment> {
  return apiFetch<Environment>(`/environments/${id}`, { token, cache: 'no-store' })
}

export function createEnvironment(token: string, data: EnvironmentCreate): Promise<Environment> {
  return apiFetch<Environment>('/environments', {
    method: 'POST',
    token,
    body: JSON.stringify(data),
  })
}

export function updateEnvironment(
  token: string,
  id: number,
  data: EnvironmentUpdate,
  options: Pick<RequestInit, 'keepalive'> = {},
): Promise<Environment> {
  return apiFetch<Environment>(`/environments/${id}`, {
    ...options,
    method: 'PATCH',
    token,
    body: JSON.stringify(data),
  })
}

export function deleteEnvironment(token: string, id: number): Promise<null> {
  return apiFetch<null>(`/environments/${id}`, { method: 'DELETE', token })
}

export function uploadEnvironmentFile(
  token: string,
  id: number,
  category: 'demand' | 'pv' | 'building-parameters',
  file: File,
): Promise<EnvironmentFileUploadResponse> {
  const formData = new FormData()
  formData.append('file', file)

  return apiFetch<EnvironmentFileUploadResponse>(
    `/environments/${id}/files/${encodeURIComponent(category)}`,
    {
      method: 'POST',
      token,
      body: formData,
    },
  )
}

// ─── Building types ─────────────────────────────────────────────────────────

export interface Building {
  id: number
  name: string
  building_type: string
  floor_area_m2: number
  num_floors: number
  construction_year: number | null
  height_m: number | null
  latitude: number | null
  longitude: number | null
  is_energy_hub: boolean
  connected_to_network: boolean
  heating_demand_kwh_m2_yr: number | null
  cooling_demand_kwh_m2_yr: number | null
  electricity_demand_kwh_m2_yr: number | null
  environment_id: number
}

export function getBuildings(token: string, envId: number): Promise<Building[]> {
  return apiFetchAll<Building>(`/environments/${envId}/buildings`, { token, cache: 'no-store' })
}

export type BuildingUpdate = Partial<
  Pick<
    Building,
    | 'name'
    | 'building_type'
    | 'floor_area_m2'
    | 'num_floors'
    | 'construction_year'
    | 'height_m'
    | 'latitude'
    | 'longitude'
    | 'is_energy_hub'
    | 'connected_to_network'
    | 'heating_demand_kwh_m2_yr'
    | 'cooling_demand_kwh_m2_yr'
    | 'electricity_demand_kwh_m2_yr'
  >
>

export function updateBuilding(token: string, buildingId: number, data: BuildingUpdate): Promise<Building> {
  return apiFetch<Building>(`/buildings/${buildingId}`, {
    method: 'PATCH',
    token,
    body: JSON.stringify(data),
  })
}

// ─── Asset types ─────────────────────────────────────────────────────────────

export interface Asset {
  id: number
  name: string
  asset_type: string
  capacity_kw: number
  storage_kwh: number | null
  efficiency: number | null
  environment_id: number
  building_id: number | null
}

export function getAssets(token: string, envId: number): Promise<Asset[]> {
  return apiFetchAll<Asset>(`/environments/${envId}/assets`, { token, cache: 'no-store' })
}

/** The assets of an environment by the building they are in. */
export async function getAssetsByBuilding(token: string, envId: number): Promise<Record<number, Asset[]>> {
  const byBuilding: Record<number, Asset[]> = {}
  for (const asset of await getAssets(token, envId)) {
    if (asset.building_id != null) (byBuilding[asset.building_id] ??= []).push(asset)
  }
  return byBuilding
}

export function getBuildingAssets(token: string, buildingId: number): Promise<Asset[]> {
  return apiFetchAll<Asset>(`/assets?building_id=${buildingId}`, { token, cache: 'no-store' })
}

export interface AssetCreate {
  name: string
  asset_type: string
  capacity_kw: number
  storage_kwh?: number | null
  efficiency?: number | null
  building_id: number
}

export function createAsset(token: string, data: AssetCreate): Promise<Asset> {
  return apiFetch<Asset>('/assets', {
    method: 'POST',
    token,
    body: JSON.stringify(data),
  })
}

export function deleteAsset(token: string, assetId: number): Promise<null> {
  return apiFetch<null>(`/assets/${assetId}`, { method: 'DELETE', token })
}

// ─── LEC types ───────────────────────────────────────────────────────────────

export interface LECTopologyRow {
  bus: number
  name: string
  ps_limit_kw: number
  ph_limit_kw: number
  soc_ini_pct: number
  soc_max_pct: number
  soc_min_pct: number
  pess_limit_kw: number
  battery_capacity_kwh: number
  e_cycle: number
  pess_ramp_kw: number
  eff_ch_pct: number
  eff_dis_pct: number
}

export interface LECTopologies {
  topologies: Record<string, LECTopologyRow[]>
}

export interface LEC {
  id: number
  name: string
  description: string | null
  transformer_capacity_kw: number
  topologies: Record<string, LECTopologyRow[]>
  environment_id: number
  building_ids: number[]
  created_at: string
  updated_at: string
}

export interface LECCreate {
  name: string
  description?: string | null
  transformer_capacity_kw: number
}

export interface LECUpdate {
  name?: string
  description?: string | null
  transformer_capacity_kw?: number
}

export function getLecs(token: string, envId: number): Promise<LEC[]> {
  return apiFetch<LEC[]>(`/environments/${envId}/lecs`, { token, cache: 'no-store' })
}

export function createLec(token: string, envId: number, data: LECCreate): Promise<LEC> {
  return apiFetch<LEC>(`/environments/${envId}/lecs`, {
    method: 'POST',
    token,
    body: JSON.stringify(data),
  })
}

export function updateLec(token: string, lecId: number, data: LECUpdate): Promise<LEC> {
  return apiFetch<LEC>(`/lecs/${lecId}`, {
    method: 'PATCH',
    token,
    body: JSON.stringify(data),
  })
}

export function deleteLec(token: string, lecId: number): Promise<null> {
  return apiFetch<null>(`/lecs/${lecId}`, { method: 'DELETE', token })
}

export function deleteBuilding(token: string, buildingId: number): Promise<null> {
  return apiFetch<null>(`/buildings/${buildingId}`, { method: 'DELETE', token })
}

export function addBuildingToLec(token: string, lecId: number, buildingId: number): Promise<LEC> {
  return apiFetch<LEC>(`/lecs/${lecId}/buildings`, {
    method: 'POST',
    token,
    body: JSON.stringify({ building_id: buildingId }),
  })
}

export function removeBuildingFromLec(token: string, lecId: number, buildingId: number): Promise<LEC> {
  return apiFetch<LEC>(`/lecs/${lecId}/buildings/${buildingId}`, {
    method: 'DELETE',
    token,
  })
}

export function getLecTopologies(token: string, lecId: number): Promise<LECTopologies> {
  return apiFetch<LECTopologies>(`/lecs/${lecId}/topologies`, { token, cache: 'no-store' })
}

export function updateLecTopologies(
  token: string,
  lecId: number,
  data: LECTopologies,
): Promise<LECTopologies> {
  return apiFetch<LECTopologies>(`/lecs/${lecId}/topologies`, {
    method: 'PUT',
    token,
    body: JSON.stringify(data),
  })
}

// ─── Simulation types ────────────────────────────────────────────────────────

export interface Simulation {
  id: number
  status: 'PENDING' | 'RUNNING' | 'COMPLETED' | 'FAILED'
  created_at: string
  updated_at: string
  scenario_id: number
}

export function listEnvironmentSimulations(
  token: string,
  envId: number,
): Promise<EnvironmentSimulationResponse[]> {
  return apiFetch<EnvironmentSimulationResponse[]>(`/environments/${envId}/simulations`, { token, cache: 'no-store' })
}

/** Creates a simulation of a building or a community and queues it. */
export function createEnvironmentSimulation(
  token: string,
  envId: number,
  data: EnvironmentSimulationCreate,
): Promise<SimulationResponse> {
  return apiFetch<SimulationResponse>(`/environments/${envId}/simulations`, {
    method: 'POST',
    token,
    body: JSON.stringify(data),
  })
}

export interface Scenario {
  id: number
  name: string
  environment_id: number
  created_at: string
  updated_at: string
}

export function getScenarios(token: string, envId: number): Promise<Scenario[]> {
  return apiFetch<Scenario[]>(`/environments/${envId}/scenarios`, { token, cache: 'no-store' })
}

// ─── Environment Run types ───────────────────────────────────────────────────

export interface EnvironmentRunKpis {
  SC: number
  SS: number
  BESS: number
  FP: number
  Cap: number
  Cost: number
  row_id: string
}

/**
 * Per-simulation result block produced by the TROEF building-model algorithm.
 * Stored inside `EnvironmentRun.result_summary` as `{ [simulationId]: TroefSimRunData }`.
 *
 * KPI keys use lowercase snake_case to match the Python backend schema from T6.
 * Use `extractTroefSimResult` from `lib/visualization-utils` to safely read these.
 */
export interface TroefRunResultSummary {
  [simulationId: string]: {
    kpis: {
      sc: number
      ss: number
      bess: number
      fp: number
      cap: number
      cost: number
    }
    series: {
      demand: number[]
      pv: number[]
      grid_import: number[]
      grid_export: number[]
      battery_charge: number[]
      battery_discharge: number[]
      soc: number[]
      net_load: number[]
    }
    soc_start?: number
    hidden_fields: Record<string, unknown>
  }
}

export interface EnvironmentRun {
  id: number
  environment_id: number
  /** QUEUED is the initial state when a run is enqueued but not yet picked up by a worker */
  status: 'QUEUED' | 'PENDING' | 'RUNNING' | 'COMPLETED' | 'FAILED'
  algorithm: string
  selected_simulation_ids: string[]
  input_metadata_snapshot: Record<string, unknown>
  result_summary:
    | { by_simulation_id: Record<string, EnvironmentRunKpis> }
    | TroefRunResultSummary
    | null
  error_message: string | null
  celery_task_id: string | null
  started_at: string | null
  completed_at: string | null
  created_at: string
  updated_at: string
}

/** Alias for `EnvironmentRun` — matches the backend `EnvironmentRunRead` schema */
export type EnvironmentRunRead = EnvironmentRun

export interface EnvironmentRunCreate {
  algorithm: string
  selected_simulation_ids: string[]
  input_metadata_snapshot: Record<string, unknown>
}

export function createEnvironmentRun(
  token: string,
  envId: number,
  data: EnvironmentRunCreate,
): Promise<EnvironmentRun> {
  return apiFetch<EnvironmentRun>(`/environments/${envId}/runs`, {
    method: 'POST',
    token,
    body: JSON.stringify(data),
  })
}

export function getEnvironmentRun(token: string, envId: number, runId: number): Promise<EnvironmentRun> {
  return apiFetch<EnvironmentRun>(`/environments/${envId}/runs/${runId}`, { token, cache: 'no-store' })
}

/** Hourly battery power (kW) by direction. Split by convention in the backend, not measured. */
export interface BatteryFlowSeries {
  pv_to_battery: number[]
  grid_to_battery: number[]
  battery_to_demand: number[]
  battery_to_grid: number[]
}

export interface BatteryFlows {
  flows: BatteryFlowSeries | null
  /** The check the run did not pass, when it cannot be split. */
  reason: 'community' | 'incomplete' | 'power_balance' | 'battery_energy' | 'both_directions' | null
  /** Hours that did not pass that check. */
  failed_hours: number
}

export function getRunBatteryFlows(token: string, envId: number, runId: number, simulationId: string): Promise<BatteryFlows> {
  return apiFetch<BatteryFlows>(
    `/environments/${envId}/runs/${runId}/battery-flows?simulation_id=${encodeURIComponent(simulationId)}`,
    { token, cache: 'no-store' },
  )
}

export function listEnvironmentRuns(token: string, envId: number): Promise<EnvironmentRun[]> {
  return apiFetchAll<EnvironmentRun>(`/environments/${envId}/runs`, { token, cache: 'no-store' })
}

// ─── Scoped parameters ────────────────────────────────────────────────────────

export interface ScopedParameters {
  parameters: Record<string, unknown>
}

export function getLecParameters(token: string, lecId: number): Promise<ScopedParameters> {
  return apiFetch<ScopedParameters>(`/lecs/${lecId}/parameters`, { token, cache: 'no-store' })
}

export function setLecParameters(token: string, lecId: number, parameters: Record<string, unknown>): Promise<ScopedParameters> {
  return apiFetch<ScopedParameters>(`/lecs/${lecId}/parameters`, { method: 'PUT', token, body: JSON.stringify({ parameters }) })
}

export function getBuildingParameters(token: string, buildingId: number): Promise<ScopedParameters> {
  return apiFetch<ScopedParameters>(`/buildings/${buildingId}/parameters`, { token, cache: 'no-store' })
}

export function setBuildingParameters(token: string, buildingId: number, parameters: Record<string, unknown>): Promise<ScopedParameters> {
  return apiFetch<ScopedParameters>(`/buildings/${buildingId}/parameters`, { method: 'PUT', token, body: JSON.stringify({ parameters }) })
}

export function getAssetParameters(token: string, assetId: number): Promise<ScopedParameters> {
  return apiFetch<ScopedParameters>(`/assets/${assetId}/parameters`, { token, cache: 'no-store' })
}

export function setAssetParameters(token: string, assetId: number, parameters: Record<string, unknown>): Promise<ScopedParameters> {
  return apiFetch<ScopedParameters>(`/assets/${assetId}/parameters`, { method: 'PUT', token, body: JSON.stringify({ parameters }) })
}

export function createBuilding(token: string, envId: number, data: { name: string; building_type: string; floor_area_m2: number; connected_to_network?: boolean; latitude?: number; longitude?: number }): Promise<Building> {
  return apiFetch<Building>(`/environments/${envId}/buildings`, { method: 'POST', token, body: JSON.stringify(data) })
}
