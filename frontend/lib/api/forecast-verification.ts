import { apiFetch } from '@/lib/api/core'

// ─── Request & Response Types ────────────────────────────────────────────────

export interface MultivariateScoreRequest {
  actuals: number[][]
  candidate_ensembles: number[][][]
  baseline_ensembles?: number[][][] | null
  variogram_order_p?: number
  weights?: number[][] | null
}

export interface MultivariateEnsembleScoreSummary {
  mean_energy_score: number
  mean_variogram_score: number
  per_case_energy_scores: number[]
  per_case_variogram_scores: number[]
}

export interface MultivariateBaselineScoreSummary extends MultivariateEnsembleScoreSummary {
  ensemble_size: number
}

export interface MultivariateScoreBaselineDelta {
  energy_score_delta: number
  energy_skill_score: number | null
  variogram_score_delta: number
  variogram_skill_score: number | null
  improved_on_energy_score: boolean
  improved_on_variogram_score: boolean
}

export interface MultivariateScoreResponse {
  n_cases: number
  dimension: number
  ensemble_size: number
  variogram_order_p: number
  candidate: MultivariateEnsembleScoreSummary
  baseline: MultivariateBaselineScoreSummary | null
  baseline_delta: MultivariateScoreBaselineDelta | null
  data_source: 'user_supplied'
}

export interface CoverageBacktestRequest {
  experiment_id?: number | null
  actuals?: number[] | null
  lower?: number[] | null
  upper?: number[] | null
  alpha?: number
  significance_level?: number
  baseline_lower?: number[] | null
  baseline_upper?: number[] | null
}

export interface LikelihoodRatioTestResult {
  lr_stat: number
  df: number
  p_value: number
  passes: boolean
}

export interface ChristoffersenIndependenceResult extends LikelihoodRatioTestResult {
  degenerate: boolean
}

export interface SingleCoverageBacktestResult {
  n_samples: number
  alpha: number
  nominal_coverage: number
  picp: number
  ace: number
  winkler_score: number
  pinaw: number | null
  mean_width: number
  inverted_interval_count: number
  n_exceedances: number
  n_covered: number
  empirical_exceedance_rate: number
  exceedance_sequence: number[]
  transitions: { n00: number; n01: number; n10: number; n11: number }
  transition_probabilities: { pi_01: number; pi_11: number; pi_2: number }
  kupiec_uc: LikelihoodRatioTestResult
  christoffersen_ind: ChristoffersenIndependenceResult
  conditional_coverage_cc: LikelihoodRatioTestResult
  passes_uc: boolean
  passes_ind: boolean
  passes_cc: boolean
}

export interface CoverageBacktestBaselineDelta {
  winkler_delta: number
  winkler_skill_score: number | null
  picp_delta: number
  ace_abs_reduction: number
  passes_uc_upgraded: boolean
  passes_ind_upgraded: boolean
  passes_cc_upgraded: boolean
}

export interface CoverageBacktestResponse extends SingleCoverageBacktestResult {
  significance_level: number
  baseline: SingleCoverageBacktestResult | null
  baseline_delta: CoverageBacktestBaselineDelta | null
  data_source: 'database_experiment' | 'user_supplied'
  hydrated_experiment_id: number | null
  hydration_notes: string[]
}

export type DmLossFn = 'mae' | 'mse'
export type DmAlternative = 'two_sided' | 'candidate_better' | 'baseline_better'

export interface DieboldMarianoRequest {
  candidate_experiment_id?: number | null
  baseline_experiment_id?: number | null
  candidate_losses?: number[] | null
  baseline_losses?: number[] | null
  actuals?: number[] | null
  candidate_forecast?: number[] | null
  baseline_forecast?: number[] | null
  loss_fn?: DmLossFn
  horizon?: number
  max_lag?: number | null
  significance_level?: number
  alternative?: DmAlternative
}

export interface DieboldMarianoBaselineDelta {
  mean_candidate_loss: number
  mean_baseline_loss: number
  mean_loss_diff: number
  loss_reduction_pct: number | null
}

export interface DieboldMarianoResponse {
  n_samples: number
  horizon: number
  max_lag: number
  alternative: DmAlternative
  significance_level: number
  loss_fn: string
  dm_stat: number
  modified_dm_stat: number
  finite_sample_factor: number
  degrees_of_freedom: number
  p_value: number
  hac_variance: number
  degenerate_zero_variance: boolean
  statistically_significant: boolean
  winner: 'candidate' | 'baseline' | 'tie'
  baseline_delta: DieboldMarianoBaselineDelta
  data_source: 'database_experiments' | 'user_supplied'
  hydrated_candidate_experiment_id: number | null
  hydrated_baseline_experiment_id: number | null
  hydration_notes: string[]
}

export type ConformalMintMethod = 'mint_shrink' | 'wls_var' | 'ols' | 'bottom_up'

export interface ConformalMintRequest {
  hierarchy?: Record<string, unknown> | null
  summing_matrix?: number[][] | null
  series_names?: string[] | null
  calibration_base_forecasts: number[][]
  calibration_actuals: number[][]
  test_base_forecasts: number[][]
  test_actuals?: number[][] | null
  alpha?: number
  method?: ConformalMintMethod
  non_negative?: boolean
  asymmetric_conformal?: boolean
}

export interface ConformalMintSeriesComparison {
  series_name: string
  is_aggregate: boolean
  conformal_lower_radius: number
  conformal_upper_radius: number
  mean_width_conformal: number
  mean_width_gaussian: number
  negative_bounds_conformal: number
  negative_bounds_gaussian: number
  picp_conformal: number | null
  picp_gaussian: number | null
  ace_conformal: number | null
  ace_gaussian: number | null
  winkler_conformal: number | null
  winkler_gaussian: number | null
  winkler_delta: number | null
}

export interface ConformalMintResponse {
  method: ConformalMintMethod
  alpha: number
  nominal_coverage: number
  non_negative: boolean
  asymmetric_conformal: boolean
  n_calibration: number
  n_test: number
  n_total_series: number
  series_names: string[]
  aggregate_names: string[]
  bottom_names: string[]
  shrinkage_intensity: number | null
  reconciled_point_forecasts: number[][]
  conformal_intervals: {
    lower: number[][]
    upper: number[][]
    lower_radii: number[]
    upper_radii: number[]
  }
  gaussian_baseline_intervals: {
    lower: number[][]
    upper: number[][]
  }
  coherence: {
    base_max_incoherence: number
    reconciled_max_incoherence: number
    is_coherent: boolean
  }
  non_negative_violations_conformal: number
  non_negative_violations_gaussian_baseline: number
  baseline_delta: {
    per_series_comparison: ConformalMintSeriesComparison[]
    mean_picp_conformal: number | null
    mean_picp_gaussian: number | null
    mean_winkler_conformal: number | null
    mean_winkler_gaussian: number | null
    winkler_improvement_pct: number | null
    negative_bounds_eliminated: number
  }
  data_source: 'user_supplied'
}

// ─── API Client Functions ────────────────────────────────────────────────────

export async function runMultivariateForecastScore(
  payload: MultivariateScoreRequest,
  token: string,
): Promise<MultivariateScoreResponse> {
  return apiFetch<MultivariateScoreResponse>(
    '/api/v1/forecast-verification/multivariate-score',
    {
      method: 'POST',
      token,
      body: JSON.stringify(payload),
    },
  )
}

export async function runCoverageBacktest(
  payload: CoverageBacktestRequest,
  token: string,
): Promise<CoverageBacktestResponse> {
  return apiFetch<CoverageBacktestResponse>(
    '/api/v1/forecast-verification/coverage-backtest',
    {
      method: 'POST',
      token,
      body: JSON.stringify(payload),
    },
  )
}

export async function runDieboldMarianoTest(
  payload: DieboldMarianoRequest,
  token: string,
): Promise<DieboldMarianoResponse> {
  return apiFetch<DieboldMarianoResponse>(
    '/api/v1/forecast-verification/diebold-mariano',
    {
      method: 'POST',
      token,
      body: JSON.stringify(payload),
    },
  )
}

export async function runConformalMintReconciliation(
  payload: ConformalMintRequest,
  token: string,
): Promise<ConformalMintResponse> {
  return apiFetch<ConformalMintResponse>(
    '/api/v1/forecast-verification/conformal-mint',
    {
      method: 'POST',
      token,
      body: JSON.stringify(payload),
    },
  )
}
