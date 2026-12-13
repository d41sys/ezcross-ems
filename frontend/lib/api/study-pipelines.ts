import { apiFetch } from '@/lib/api/core'

export type SamplePresetId =
  | 'nl_office_pv_bess'
  | 'nl_congested_zero_export'
  | 'se_campus_multi_energy'
  | 'be_living_lab_lec'

export type DataSourceTag =
  | 'database_timeseries'
  | 'database_assets_physics_profile'
  | 'user_supplied'
  | 'sample_preset'

export type CandidateStrategyId =
  | 'self_consumption_bess'
  | 'tariff_arbitrage_bess'
  | 'zero_export_congested'
  | 'low_imbalance_reserve'

export type StudyCountry = 'NL' | 'SE' | 'BE'
export type OatMethod = 'topsis' | 'weighted_sum_minmax' | 'weighted_sum_vector'
export type OatPerturbationMode = 'relative' | 'additive'
export type StageStatus = 'pass' | 'warn' | 'fail'

export interface McdaCriterionInput {
  name: string
  weight: number
  direction: 'benefit' | 'cost'
}

export interface StudyPipelineRunRequest {
  environment_id?: number
  sample_preset?: SamplePresetId
  site_name?: string
  country?: StudyCountry
  latitude?: number
  grid_import_limit_kw?: number
  grid_export_limit_kw?: number
  horizon_hours?: number
  start_hour?: number
  timestep_minutes?: number
  lookahead_steps?: number
  candidate_strategies?: CandidateStrategyId[]
  discount_rate?: number
  project_lifetime_years?: number
  criteria?: McdaCriterionInput[]
  oat_delta?: number
  oat_method?: OatMethod
  oat_perturbation_mode?: OatPerturbationMode
  seed?: number
}

export interface PipelineStageSummary {
  stage_id: string
  stage_number: number
  label: string
  status: StageStatus
  data_source: DataSourceTag
  summary: string
}

export interface SiteValidationIssue {
  validator: 'site_model_v1' | 'site_validation'
  code: string
  severity: 'error' | 'warning'
  target: string
  message: string
}

export interface SiteAssetSummary {
  id: string
  name: string
  asset_type: string
  capacity_kw: number
  storage_kwh: number | null
}

export interface SiteValidationStage {
  site_id: string
  site_name: string
  country: StudyCountry
  environment_id: number | null
  sample_preset: SamplePresetId | null
  is_sample: boolean
  data_source: DataSourceTag
  grid_import_limit_kw: number
  grid_export_limit_kw: number
  asset_count: number
  building_count: number
  site_model_v1_valid: boolean
  site_validation_valid: boolean
  overall_valid: boolean
  site_fingerprint_sha256: string
  issues: SiteValidationIssue[]
  assets_summary: SiteAssetSummary[]
}

export interface ProfilesSummaryStage {
  horizon_hours: number
  timestep_minutes: number
  annualization_factor: number
  load_data_source: DataSourceTag
  pv_data_source: DataSourceTag
  heat_data_source: DataSourceTag
  total_load_kwh: number
  peak_load_kw: number
  total_pv_kwh: number
  peak_pv_kw: number
  total_heat_kwh: number
  mean_import_price_eur_per_mwh: number
  co2_kg_per_kwh: number
  timestamps: string[]
  actual_load_kw: number[]
  actual_pv_kw: number[]
  heat_demand_kw: number[]
  import_price_eur_per_mwh: number[]
}

export interface ForecastEvaluationStage {
  data_source: DataSourceTag
  naive_lag_steps: number
  rmse_kw: number
  mae_kw: number
  naive_rmse_kw: number
  naive_mae_kw: number
  rmse_skill_score: number | null
  mae_delta_kw: number
  p10_p90_coverage_pct: number
  forecast_load_kw: number[]
  forecast_pv_p50_kw: number[]
  forecast_pv_p10_kw: number[]
  forecast_pv_p90_kw: number[]
  forecast_net_load_p50_kw: number[]
  forecast_net_load_p10_kw: number[]
  forecast_net_load_p90_kw: number[]
}

export interface DispatchStrategyResult {
  strategy_id: string
  label: string
  is_baseline: boolean
  summary: Record<string, number>
  tariff_bill: Record<string, unknown>
  faas_ancillary_revenue_eur: number
  invariants_ok: boolean
  series: {
    net_grid_kw: number[]
    bess_power_kw: number[]
    soc: number[]
    pv_curtailment_kw: number[]
    deviation_kw: number[]
    baseline_net_grid_kw: number[]
    baseline_deviation_kw: number[]
  }
}

export interface DispatchComparisonStage {
  baseline_id: string
  baseline: DispatchStrategyResult
  candidates: DispatchStrategyResult[]
  all_invariants_ok: boolean
}

export interface McdaLeaderboardEntry {
  rank: number
  scenario_id: string
  score: number
}

export interface PortfolioScorecardResult {
  annualization_factor: number | null
  scenario_count: number
  scenario_ids: string[]
  scenario_scorecards: Record<
    string,
    {
      scenario_id: string
      kpi_vector: Record<string, number>
      financial_summary: {
        npv_eur: number
        irr: number | null
        irr_status: string
        simple_payback_years: number | null
        discounted_payback_years: number | null
        bcr: number | null
        roi_pct: number | null
      }
      cashflow_reconciliation: {
        annual_net_savings_eur: number
        baseline_net_annual_cost_eur: number
        scenario_net_annual_cost_eur: number
      }
      coverage: {
        overall_metric_coverage_ratio: number
      }
    }
  >
  mcda_ranking: {
    normalized_weights: Record<string, number>
    topsis: {
      closeness_coefficients: Record<string, number>
      ranks: Record<string, number>
      leaderboard: McdaLeaderboardEntry[]
    }
    weighted_sum_minmax: {
      scores: Record<string, number>
      ranks: Record<string, number>
      leaderboard: McdaLeaderboardEntry[]
    }
    pareto: {
      pareto_frontier: string[]
      dominated_scenarios: string[]
    }
    oat_sensitivity: {
      method: string
      delta: number
      base_top_scenario_id: string
      total_trials: number
      top_rank_stability_rate: number
      full_order_stability_rate: number
      rank_reversal_detected: boolean
      most_sensitive_criterion: string | null
    }
  }
  portfolio_summary: {
    best_topsis_scenario_id: string
    best_weighted_sum_scenario_id: string
    best_npv_scenario_id: string
    pareto_frontier: string[]
    top_rank_stability_rate: number
    rank_reversal_detected: boolean
    mean_metric_coverage_ratio: number
  }
}

export interface DigiresObjectiveEntry {
  objective: string
  kpi: string
  direction: string
  target_delta_pct: number
  actual_delta_pct: number | null
  met: boolean | null
}

export interface DigiresBaselineDeltaScorecard {
  evaluated_scenario_id?: string
  objectives: Record<string, DigiresObjectiveEntry>
  targets_met_count: number
  targets_evaluated_count: number
  all_evaluated_targets_met: boolean
  revenue_streams: Record<string, unknown>
}

export interface StudyPackage {
  package_version: string
  manifest: Record<string, unknown> & {
    study_fingerprint_sha256: string
    manifest_version: string
    algorithm_id: string
    baseline_id: string
    dataset_version: string
    seed: number
    horizon_steps: number
    timestep_minutes: number
  }
  signature_hmac_sha256: string
  replay_spec: Record<string, unknown>
  expected_metrics: Record<string, number>
  provenance_summary: Record<string, unknown>
}

export interface StudyPipelineRunResponse {
  pipeline_version: string
  is_sample: boolean
  sample_label: string | null
  pipeline_stages: PipelineStageSummary[]
  site_validation: SiteValidationStage
  profiles_summary: ProfilesSummaryStage
  forecast_evaluation: ForecastEvaluationStage
  dispatch_comparison: DispatchComparisonStage
  portfolio_scorecard: PortfolioScorecardResult
  digires_scorecard: DigiresBaselineDeltaScorecard
  study_package: StudyPackage
}

export interface PortfolioScorecardRequest {
  baseline: Record<string, unknown>
  scenarios: Array<{
    scenario_id: string
    pillars: Record<string, unknown>
  }>
  criteria?: McdaCriterionInput[]
  discount_rate?: number
  project_lifetime_years?: number
  oat_delta?: number
  oat_method?: OatMethod
  oat_perturbation_mode?: OatPerturbationMode
}

export interface ReplayVerifyRequest {
  study_package: Record<string, unknown>
  signature_hmac_sha256?: string
}

export interface ReplayVerifyResponse {
  signature_valid: boolean
  fingerprint_matches: boolean
  results_identical: boolean
  max_numeric_diff: number
  original_fingerprint_sha256: string
  recomputed_fingerprint_sha256: string
  checked_metrics: Record<
    string,
    {
      original: number
      recomputed: number
      abs_diff: number
    }
  >
  notes: string[]
}

export function runStudyPipeline(
  token: string,
  payload: StudyPipelineRunRequest,
  signal?: AbortSignal,
): Promise<StudyPipelineRunResponse> {
  return apiFetch<StudyPipelineRunResponse>('/study-pipelines/run', {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
    signal,
  })
}

export function evaluatePortfolioScorecard(
  token: string,
  payload: PortfolioScorecardRequest,
  signal?: AbortSignal,
): Promise<PortfolioScorecardResult> {
  return apiFetch<PortfolioScorecardResult>('/study-pipelines/scorecard', {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
    signal,
  })
}

export function verifyStudyReplay(
  token: string,
  payload: ReplayVerifyRequest,
  signal?: AbortSignal,
): Promise<ReplayVerifyResponse> {
  return apiFetch<ReplayVerifyResponse>('/study-pipelines/replay-verify', {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
    signal,
  })
}
