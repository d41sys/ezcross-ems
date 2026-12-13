import { apiFetch } from '@/lib/api/core'

export type SeriesKind = 'pv' | 'load'

export type ReconciliationMethod =
  | 'bu'
  | 'td_ahp'
  | 'td_pha'
  | 'ols'
  | 'wls_structural'
  | 'wls_variance'
  | 'mint_sample'
  | 'mint_shrink'

export type DriftVerdict = 'stable' | 'warning' | 'drift'

export interface LoadPvAciRequest {
  series_kind?: SeriesKind
  experiment_id?: number | null
  actual_kw?: number[] | null
  point_forecast_kw?: number[] | null
  clear_sky_kw?: number[] | null
  alpha?: number
  calibration_window?: number
  enbpi_window?: number
  gamma_base?: number
  gamma_drift_boost?: number
  imbalance_price_eur_per_kwh?: number
  dt_hours?: number
}

export interface RegimeShiftBacktestRequest extends LoadPvAciRequest {
  shift_step?: number | null
  variance_multiplier?: number
  bias_shift_kw?: number
  recovery_tolerance?: number
  recovery_window?: number
}

export interface HierarchySpec {
  children?: Record<string, string[]>
  edges?: Array<[string, string]>
  groups?: Record<string, Record<string, string>>
}

export interface HierarchicalReconciliationRequest {
  hierarchy?: HierarchySpec | null
  summing_matrix?: number[][] | null
  series_names?: string[] | null
  method?: ReconciliationMethod
  base_forecasts: Record<string, number[]> | number[][]
  residuals?: Record<string, number[]> | number[][] | null
  base_covariance?: number[][] | null
  historical_actuals?: Record<string, number[]> | number[][] | null
  historical_bottom_actuals?: Record<string, number[]> | number[][] | null
  actuals?: Record<string, number[]> | number[][] | null
  non_negative?: boolean
  clip_intervals_non_negative?: boolean
  confidence_levels?: number[] | null
  quantiles?: number[] | null
  center_residuals?: boolean
  include_matrices?: boolean
}

export interface HydratedExperimentMeta {
  id: number
  name: string
  rows_extracted: number
  total_rows: number
}

export interface ResidualDriftSummary {
  psi: number
  verdict: DriftVerdict | string
  reference_count: number
  current_count: number
}

export interface StrategyMetrics {
  picp: number | null
  nominal_coverage: number
  ace: number | null
  abs_ace: number
  winkler_score: number | null
  mean_width_kw: number | null
  pinaw: number | null
  mean_pinball_loss: number | null
  crps: number | null
  quantile_crossings_count: number
  inverted_interval_count: number
  n_samples: number
  miss_count: number
  max_miss_streak: number
  conservative_reserve_headroom_kw: number
  imbalance_exposure_eur: number
  mean_alpha_t: number
  drift_boost_steps: number
}

export interface StrategySeries {
  lower_kw: number[]
  point_kw: number[]
  upper_kw: number[]
  width_kw: number[]
  covered: boolean[]
  alpha_t: number[]
  rolling_picp: number[]
  psi_trace: number[]
  drift_verdict_trace: string[]
}

export interface StrategyResult {
  strategy: string
  metrics: StrategyMetrics
  series: StrategySeries
}

export interface BaselineDeltas {
  abs_ace_reduction: number
  winkler_reduction: number
  winkler_reduction_pct: number
  pinaw_delta: number | null
  max_miss_streak_reduction: number
  conservative_reserve_headroom_kw_delta: number
  imbalance_exposure_eur_delta: number
  imbalance_exposure_saved_eur: number
}

export interface PhysicsAudit {
  nighttime_steps_count: number
  nighttime_zero_collapse_ok: boolean
  clear_sky_ceiling_ok: boolean
  non_negative_ok: boolean
  quantile_crossings_count: number
}

export interface LoadPvAciResponse {
  series_kind: SeriesKind
  alpha: number
  nominal_coverage: number
  n_total_steps: number
  calibration_window: number
  enbpi_window: number
  evaluation_steps: number
  evaluation_indices: number[]
  actual_kw: number[]
  clear_sky_kw: number[] | null
  strategies: Record<string, StrategyResult>
  deltas: BaselineDeltas
  deltas_by_strategy: Record<string, BaselineDeltas>
  physics_audit: PhysicsAudit
  residual_drift_summary: ResidualDriftSummary
  hydrated_from_experiment: HydratedExperimentMeta | null
}

export interface ShiftConfig {
  shift_step: number
  shift_eval_offset: number
  variance_multiplier: number
  bias_shift_kw: number
  recovery_tolerance: number
  recovery_window: number
  post_shift_steps: number
}

export interface PostShiftStrategyMetrics {
  post_shift_picp: number | null
  post_shift_ace: number | null
  post_shift_abs_ace: number
  post_shift_winkler: number | null
  post_shift_mean_width_kw: number | null
  post_shift_pinaw: number | null
  post_shift_imbalance_exposure_eur: number
  recovery_latency_steps: number | null
  post_shift_steps: number
}

export interface PostShiftDeltas {
  post_shift_abs_ace_reduction: number
  post_shift_winkler_reduction: number
  post_shift_winkler_reduction_pct: number
  post_shift_imbalance_saved_eur: number
  candidate_recovery_latency_steps: number | null
  baseline_recovery_latency_steps: number | null
}

export interface RegimeShiftBacktestResponse extends LoadPvAciResponse {
  shift_config: ShiftConfig
  post_shift: Record<string, PostShiftStrategyMetrics>
  post_shift_deltas: PostShiftDeltas
  post_shift_deltas_by_strategy: Record<string, PostShiftDeltas>
}

export interface CoherenceDiagnostics {
  base_max_incoherence: number
  reconciled_max_incoherence: number
  is_coherent: boolean
}

export interface UnbiasednessDiagnostics {
  is_unbiased: boolean
  unbiasedness_error: number | null
  sps_error: number | null
  idempotence_error: number | null
}

export interface HierarchicalReconciliationResponse {
  method: string
  n_total: number
  n_aggregate: number
  n_bottom: number
  n_horizons: number
  series_names: string[]
  aggregate_names: string[]
  bottom_names: string[]
  base_by_series: Record<string, number[]>
  reconciled_forecasts: number[][]
  reconciled_by_series: Record<string, number[]>
  reconciled_bottom: number[][]
  shrinkage_intensity: number | null
  non_negative: boolean
  non_negative_projected_horizons: number
  coherence: CoherenceDiagnostics
  unbiasedness: UnbiasednessDiagnostics
  reconciled_covariance: number[][] | null
  reconciled_std: number[] | null
  reconciled_trace: number | null
  prediction_intervals: Record<string, Record<string, number[][]>> | null
  reconciled_quantiles: Record<string, number[][]> | null
  evaluation: Record<string, unknown> | null
  summing_matrix: number[][] | null
  projection_matrix: number[][] | null
  reconciliation_matrix: number[][] | null
}

export async function calibrateLoadPvAci(
  payload: LoadPvAciRequest,
  token: string,
  signal?: AbortSignal,
): Promise<LoadPvAciResponse> {
  return apiFetch<LoadPvAciResponse>('/api/v1/conformal-calibration/load-pv-aci', {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
    signal,
  })
}

export async function runRegimeShiftBacktest(
  payload: RegimeShiftBacktestRequest,
  token: string,
  signal?: AbortSignal,
): Promise<RegimeShiftBacktestResponse> {
  return apiFetch<RegimeShiftBacktestResponse>(
    '/api/v1/conformal-calibration/regime-shift-backtest',
    {
      method: 'POST',
      token,
      body: JSON.stringify(payload),
      signal,
    },
  )
}

export async function reconcileHierarchicalForecasts(
  payload: HierarchicalReconciliationRequest,
  token: string,
  signal?: AbortSignal,
): Promise<HierarchicalReconciliationResponse> {
  return apiFetch<HierarchicalReconciliationResponse>(
    '/api/v1/conformal-calibration/hierarchical-reconciliation',
    {
      method: 'POST',
      token,
      body: JSON.stringify(payload),
      signal,
    },
  )
}
