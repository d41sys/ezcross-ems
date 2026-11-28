import { apiFetch } from '@/lib/api/core'

export type BuildingProfileKind = 'demand' | 'pv'

export interface BuildingProfile {
  kind: BuildingProfileKind
  year: number
  row_count: number
  preview: number[]
}

export interface BuildingProfileSummary {
  kind: BuildingProfileKind
  year: number
  row_count: number
}

export interface ComparisonCreate {
  year: number
  pv_factor: number
  bat_capacity_kwh: number
  bat_power_kw: number
  soc_min: number
  soc_max: number
  soc_initial: number
  charge_efficiency: number
  discharge_efficiency: number
  power_contract_kw: number
  mpc_horizon_hours: number
  mpc_step_hours: number
}

export interface ComparisonSummary {
  id: number
  building_id: number
  year: number
  pv_factor: number
  bat_capacity_kwh: number
  bat_power_kw: number
  soc_min: number
  soc_max: number
  soc_initial: number
  charge_efficiency: number
  discharge_efficiency: number
  power_contract_kw: number
  status: 'PENDING' | 'RUNNING' | 'COMPLETED' | 'FAILED'
  task_id: string | null
  error_message: string | null
  rule_based_kpis: Record<string, number> | null
  milp_kpis: Record<string, number> | null
  mpc_kpis: Record<string, number> | null
  mpc_horizon_hours: number
  mpc_step_hours: number
  created_at: string
  completed_at: string | null
  solve_time_s: number | null
}

export interface ComparisonDispatch {
  timestamps: string[]
  rule_based: Record<string, number[]>
  milp: Record<string, number[]>
  mpc: Record<string, number[]>
}

async function uploadBuildingProfile(
  token: string,
  buildingId: number,
  kind: BuildingProfileKind,
  file: File,
): Promise<BuildingProfile> {
  const formData = new FormData()
  formData.append('file', file)
  return apiFetch<BuildingProfile>(`/buildings/${buildingId}/profiles/${kind}`, {
    method: 'POST',
    token,
    body: formData,
  })
}

export function uploadDemandProfile(token: string, buildingId: number, file: File): Promise<BuildingProfile> {
  return uploadBuildingProfile(token, buildingId, 'demand', file)
}

export function uploadPvProfile(token: string, buildingId: number, file: File): Promise<BuildingProfile> {
  return uploadBuildingProfile(token, buildingId, 'pv', file)
}

export function getBuildingProfiles(token: string, buildingId: number): Promise<BuildingProfileSummary[]> {
  return apiFetch<BuildingProfileSummary[]>(`/buildings/${buildingId}/profiles`, { token, cache: 'no-store' })
}

export function createComparison(
  token: string,
  buildingId: number,
  payload: ComparisonCreate,
): Promise<ComparisonSummary> {
  return apiFetch<ComparisonSummary>(`/buildings/${buildingId}/comparisons`, {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
  })
}

export function getComparisons(token: string, buildingId: number): Promise<ComparisonSummary[]> {
  return apiFetch<ComparisonSummary[]>(`/buildings/${buildingId}/comparisons`, { token, cache: 'no-store' })
}

export function getComparison(token: string, comparisonId: number): Promise<ComparisonSummary> {
  return apiFetch<ComparisonSummary>(`/comparisons/${comparisonId}`, { token, cache: 'no-store' })
}

export function getComparisonDispatch(token: string, comparisonId: number): Promise<ComparisonDispatch> {
  return apiFetch<ComparisonDispatch>(`/comparisons/${comparisonId}/dispatch`, { token, cache: 'no-store' })
}
