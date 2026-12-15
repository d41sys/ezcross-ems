import { apiFetch } from '@/lib/api/core'

export type NcDrPresetId =
  | 'clean_weather_shift_nl'
  | 'pre_event_sandbagging_30pct'
  | 'high_rebound_ev_depot_se'

export type MtuPresetId =
  | 'nl_solar_ramp_negative_prices'
  | 'be_capacity_peak_15min'
  | 'se_bess_intraday_arbitrage'

export type CblMethodId =
  | 'ten_of_ten'
  | 'high_4_of_5'
  | 'middle_4_of_6'
  | 'same_day_adjusted'
  | 'weather_regression'

export type GamingRiskTier = 'low' | 'moderate' | 'high'

export type ComplianceDataSource =
  | 'database_environment_with_sample_profile'
  | 'database_environment_with_custom_series'
  | 'sample_preset'
  | 'user_supplied'

export interface EnvironmentComplianceContext {
  environment_id: number
  environment_name: string
  country: string
  transformer_capacity_kw: number | null
  pv_capacity_kw: number
  bess_power_kw: number
  bess_storage_kwh: number
  asset_count: number
}

export interface NcDrAuditRequest {
  environment_id?: number | null
  preset?: NcDrPresetId
  historical_days_kw?: number[][]
  event_day_metered_kw?: number[]
  counterfactual_true_load_kw?: number[]
  event_window_indices?: number[]
  pre_event_window_indices?: number[]
  post_event_window_indices?: number[]
  historical_days_temp_c?: number[][]
  event_day_temp_c?: number[]
  heating_base_temp_c?: number
  cooling_base_temp_c?: number
  dt_hours?: number
  dr_activation_price_eur_per_mwh?: number
  brp_imbalance_price_eur_per_mwh?: number
  sda_cap_fraction?: number
  dmd_submeter_curtailment_kwh?: number
  expected_weather_shift_kw?: number
}

export interface CblMethodResult {
  method_id: CblMethodId
  method_label: string
  cbl_kw: number[]
  event_window_cbl_kw: number[]
  true_curtailment_kwh: number
  claimed_curtailment_kwh: number
  signed_curtailment_error_kwh: number
  bias_kw: number
  relative_bias_pct: number
  rrmse_pct: number
  mae_kw: number
  fair_dmd_value_eur: number
  aggregator_settlement_eur: number
  brp_transfer_eur: number
  settlement_conservation_error_eur: number
  settlement_conserved: boolean
  brp_imbalance_exposure_eur: number
  rrmse_reduction_vs_ten_of_ten_pct: number
  abs_settlement_error_reduction_vs_ten_of_ten_eur: number
  used_temperature?: boolean | null
}

export interface BaselineDeltaEntry {
  rrmse_reduction_pct: number
  abs_settlement_error_reduction_eur: number
}

export interface NcDrCblBenchmarkResponse {
  n_historical_days: number
  n_steps: number
  dt_hours: number
  event_window_indices: number[]
  pre_event_window_indices: number[]
  dr_activation_price_eur_per_mwh: number
  brp_imbalance_price_eur_per_mwh: number
  sda_cap_fraction: number
  sda_raw_ratio: number
  sda_applied_ratio: number
  sda_was_capped: boolean
  weather_regression_used_temperature: boolean
  true_curtailment_kwh: number
  fair_dmd_value_eur: number
  best_method_id: CblMethodId
  all_settlements_conserved: boolean
  methods: CblMethodResult[]
  baseline_delta_vs_ten_of_ten: Record<string, BaselineDeltaEntry>
}

export interface GamingScoreBreakdown {
  pre_event_zscore_points: number
  sda_manipulation_points: number
  dmd_divergence_points: number
  post_event_rebound_points: number
}

export interface GamingRiskAuditResponse {
  pre_event_window_indices: number[]
  post_event_window_indices: number[]
  historical_pre_event_mean_kw: number
  historical_pre_event_std_kw: number
  event_pre_event_mean_kw: number
  expected_weather_shift_kw: number
  unexplained_pre_event_shift_kw: number
  pre_event_inflation_zscore: number
  sda_manipulation_index_raw: number
  sda_manipulation_index: number
  post_event_excess_kwh: number
  post_event_rebound_ratio: number
  true_dmd_curtailment_kwh: number
  sda_claimed_curtailment_kwh: number
  ten_of_ten_claimed_curtailment_kwh: number
  dmd_divergence_kwh: number
  dmd_divergence_ratio: number
  unearned_payout_eur: number
  ten_of_ten_overpayment_eur: number
  sda_vs_unadjusted_overpayment_delta_eur: number
  score_breakdown: GamingScoreBreakdown
  composite_risk_score: number
  risk_tier: GamingRiskTier
  mitigation_flags: string[]
}

export interface NcDrAuditResponse {
  scenario_id: string
  scenario_label: string
  scenario_description: string
  is_sample_preset: boolean
  data_source: ComplianceDataSource
  country: string
  environment_context: EnvironmentComplianceContext | null
  event_day_metered_kw: number[]
  counterfactual_true_load_kw: number[]
  benchmark: NcDrCblBenchmarkResponse
  gaming_audit: GamingRiskAuditResponse
}

export interface Mtu15MinImpactRequest {
  environment_id?: number | null
  preset?: MtuPresetId
  load_15min_kw?: number[]
  pv_15min_kw?: number[]
  bess_dispatch_15min_kw?: number[]
  price_15min_eur_per_mwh?: number[]
  imbalance_price_15min_eur_per_mwh?: number[]
  committed_schedule_60min_kw?: number[]
  capacity_tariff_eur_per_kw?: number
}

export interface Mtu15MinSeries {
  net_15min_kw: number[]
  net_60min_expanded_kw: number[]
  price_15min_eur_per_mwh: number[]
  price_60min_expanded_eur_per_mwh: number[]
  bess_dispatch_15min_kw: number[]
  committed_60min_expanded_kw: number[]
}

export interface Mtu15MinImpactResponse {
  scenario_id: string
  scenario_label: string
  scenario_description: string
  is_sample_preset: boolean
  data_source: ComplianceDataSource
  country: string
  environment_context: EnvironmentComplianceContext | null
  n_quarters: number
  n_hours: number
  dt_hours: number
  total_net_energy_15min_kwh: number
  total_net_energy_60min_kwh: number
  energy_conservation_error_kwh: number
  energy_conserved: boolean
  energy_cost_60min_eur: number
  energy_cost_15min_eur: number
  energy_cost_delta_eur: number
  intra_hour_ramp_capture_kwh: number
  intra_hour_arbitrage_gain_eur: number
  peak_60min_kw: number
  peak_15min_kw: number
  peak_visibility_delta_kw: number
  capacity_tariff_eur_per_kw: number
  peak_tariff_60min_eur: number
  peak_tariff_15min_eur: number
  peak_tariff_delta_eur: number
  negative_price_export_kwh_60min: number
  negative_price_export_kwh_15min: number
  negative_price_exposure_avoided_eur: number
  brp_imbalance_kwh_60min: number
  brp_imbalance_kwh_15min: number
  brp_imbalance_penalty_60min_eur: number
  brp_imbalance_penalty_15min_eur: number
  brp_imbalance_reduction_eur: number
  brp_imbalance_reduction_pct: number
  series: Mtu15MinSeries
}

export function runNcDrAudit(
  token: string,
  payload: NcDrAuditRequest,
  signal?: AbortSignal,
): Promise<NcDrAuditResponse> {
  return apiFetch<NcDrAuditResponse>('/market-compliance/nc-dr-audit', {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
    signal,
    cache: 'no-store',
  })
}

export function runMtu15MinImpact(
  token: string,
  payload: Mtu15MinImpactRequest,
  signal?: AbortSignal,
): Promise<Mtu15MinImpactResponse> {
  return apiFetch<Mtu15MinImpactResponse>('/market-compliance/mtu-15min-impact', {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
    signal,
    cache: 'no-store',
  })
}
