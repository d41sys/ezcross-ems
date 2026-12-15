/**
 * Baseline-Delta, Schedule Imbalance (P5), and Time-Varying Grid Limits (P12) API Client.
 */

import { apiFetch } from '@/lib/api/core'
import type { AlgorithmResult, ProblemSummary } from '@/lib/api/algorithm-comparison'

export interface MetricDelta {
  baseline: number
  candidate: number
  delta_abs: number
  delta_pct: number | null
}

export interface ScheduleImbalanceInterval {
  step: number
  committed_kw: number
  actual_kw: number
  deviation_kw: number
  imbalance_kwh: number
  settlement_eur: number
}

export interface ScheduleImbalanceResponse {
  horizon_steps: number
  timestep_minutes: number
  dt_hours: number
  deviation_kw: number[]
  positive_imbalance_kwh: number
  negative_imbalance_kwh: number
  total_imbalance_volume_kwh: number
  net_imbalance_kwh: number
  imbalance_cost_eur: number
  imbalance_revenue_eur: number
  net_imbalance_settlement_eur: number
  schedule_adherence_pct: number
  intervals_within_tolerance_pct: number
  max_abs_deviation_kw: number
  intervals: ScheduleImbalanceInterval[]
}

export interface BaselineDeltaSummary {
  cost_savings_eur: number | null
  cost_savings_pct: number | null
  peak_reduction_kw: number | null
  peak_reduction_pct: number | null
  co2_reduction_kg: number | null
  co2_reduction_pct: number | null
  self_sufficiency_delta_pp: number | null
  self_consumption_delta_pp: number | null
}

export interface BaselineDeltaRequest {
  baseline_simulation_id: number
  candidate_simulation_id: number
  committed_schedule_kw?: number[] | null
  imbalance_short_price_eur_mwh?: number
  imbalance_long_price_eur_mwh?: number
  timestep_minutes?: number
}

export interface BaselineDeltaResponse {
  baseline_simulation_id: number
  candidate_simulation_id: number
  baseline_algorithm: string | null
  candidate_algorithm: string | null
  metrics: Record<string, MetricDelta>
  summary: BaselineDeltaSummary
  imbalance: ScheduleImbalanceResponse | null
}

export interface ScheduleImbalanceRequest {
  committed_schedule_kw: number[]
  actual_net_grid_kw: number[]
  imbalance_short_price_eur_mwh?: number | number[]
  imbalance_long_price_eur_mwh?: number | number[]
  timestep_minutes?: number
}

export interface GridLimitAlgorithmResult extends AlgorithmResult {
  grid_limit_breach_steps?: number | null
  max_import_utilization_pct?: number | null
  zero_export_window_steps?: number | null
  curtailed_during_zero_export_kwh?: number | null
}

export interface GridLimitComparisonRequest {
  algorithm_names: string[]
  environment_id: number
  horizon_hours: number
  pv_forecast_p50: number[]
  demand_forecast: number[]
  grid_limit_kw?: number
  grid_import_limit_profile_kw?: number[] | null
  grid_export_limit_profile_kw?: number[] | null
  zero_export_hours?: number[] | null
  import_prices?: number[] | null
  export_prices?: number[] | null
  battery_capacity_kw?: number | null
  battery_capacity_kwh?: number | null
  timeout_seconds?: number
}

export interface GridLimitComparisonResponse {
  algorithms: GridLimitAlgorithmResult[]
  problem_summary: ProblemSummary
}

export interface ScenarioStrategyRecord {
  id: number
  name: string
  scenario_id: number
  scope: string
  algorithm: string
}

export interface StrategySimulationRecord {
  id: number
  strategy_id: number
  status: 'PENDING' | 'RUNNING' | 'COMPLETED' | 'FAILED'
  algorithm_used: string | null
  horizon_hours: number
  kpis: Record<string, unknown> | null
  solve_time_s: number | null
  created_at: string
}

export function computeBaselineDelta(
  token: string,
  request: BaselineDeltaRequest,
): Promise<BaselineDeltaResponse> {
  return apiFetch<BaselineDeltaResponse>('/kpi/baseline-delta', {
    method: 'POST',
    token,
    body: JSON.stringify(request),
  })
}

export function evaluateScheduleImbalance(
  token: string,
  request: ScheduleImbalanceRequest,
): Promise<ScheduleImbalanceResponse> {
  return apiFetch<ScheduleImbalanceResponse>('/kpi/schedule-imbalance', {
    method: 'POST',
    token,
    body: JSON.stringify(request),
  })
}

export function runGridLimitComparison(
  token: string,
  request: GridLimitComparisonRequest,
): Promise<GridLimitComparisonResponse> {
  return apiFetch<GridLimitComparisonResponse>('/algorithm-comparison/run', {
    method: 'POST',
    token,
    body: JSON.stringify(request),
  })
}

export function getScenarioStrategies(
  token: string,
  scenarioId: number,
): Promise<ScenarioStrategyRecord[]> {
  return apiFetch<ScenarioStrategyRecord[]>(`/scenarios/${scenarioId}/strategies`, {
    token,
    cache: 'no-store',
  })
}

export function getStrategySimulations(
  token: string,
  strategyId: number,
): Promise<StrategySimulationRecord[]> {
  return apiFetch<StrategySimulationRecord[]>(`/strategies/${strategyId}/simulations`, {
    token,
    cache: 'no-store',
  })
}
