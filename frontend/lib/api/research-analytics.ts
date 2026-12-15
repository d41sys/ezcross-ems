/**
 * Research Analytics Studio API Client (P11, P13, P15, P16, P17, P19).
 *
 * Wraps the unified `/analytics/*` endpoints through `apiFetch`.
 */

import { apiFetch } from '@/lib/api/core'

export interface AnalyticsCallOptions {
  token?: string
}

// ── Catalog ──────────────────────────────────────────────────────────────────

export interface AnalyticsModuleCatalogItem {
  code: string
  slug: string
  title: string
  endpoint: string
  standards: string[]
  description: string
  supports_simulation_input: boolean
  status: 'ready'
}

export interface AnalyticsCatalogResponse {
  modules: AnalyticsModuleCatalogItem[]
}

// ── P11: Time-Resolved Carbon Accounting ─────────────────────────────────────

export type CarbonCountry = 'NL' | 'SE' | 'BE' | 'DE' | 'EU'

export interface CarbonScenarioProfile {
  demand_kwh: number[]
  grid_import_kwh: number[]
  grid_export_kwh?: number[]
  self_consumed_cfe_kwh?: number[]
  contracted_gc_kwh?: number[]
  cfe_generation_kwh?: number[]
}

export interface CarbonAssetEmbodiedItem {
  type: string
  capacity_unit_value: number
  embodied_kg_per_unit?: number
  lifetime_years?: number
}

export interface CarbonAccountingRequest {
  simulation_id?: number | null
  country?: CarbonCountry
  interval_minutes?: number
  baseline?: CarbonScenarioProfile
  controlled?: CarbonScenarioProfile
  grid_avg_factor_g_per_kwh?: number | number[]
  residual_mix_factor_g_per_kwh?: number | number[]
  contracted_factor_g_per_kwh?: number | number[]
  marginal_factor_g_per_kwh?: number | number[]
  export_credit_factor_g_per_kwh?: number | number[]
  grid_cfe_share?: number | number[]
  credit_exports?: boolean
  assets?: CarbonAssetEmbodiedItem[]
  annualization_factor?: number
  annual_operational_avoided_kg?: number
  annualized_net_cost_eur?: number
  analysis_horizon_years?: number
}

export interface CarbonScope2MethodResult {
  emissions_kg: number
  emissions_t: number
  weighted_intensity_g_per_kwh: number
  consumption_intensity_g_per_kwh: number
  grid_import_kwh?: number
  matched_contracted_gc_kwh?: number
  residual_import_kwh?: number
}

export interface CarbonScope2DualBlock {
  location_based: CarbonScope2MethodResult
  market_based: CarbonScope2MethodResult
  market_minus_location_kg: number
}

export interface CarbonCfeBlock {
  total_demand_kwh: number
  total_cfe_generation_kwh: number
  matched_cfe_kwh: number
  cfe_247_pct: number
  annual_volumetric_match_pct: number
  temporal_gap_pct: number
  fully_matched_intervals: number
  partial_cfe_intervals: number
  zero_cfe_intervals: number
}

export interface CarbonAccountingResponse {
  source_simulation_id: number | null
  country: string
  intervals: number
  interval_minutes: number
  horizon_hours: number
  scope2_dual_reporting: {
    baseline: CarbonScope2DualBlock
    controlled: CarbonScope2DualBlock
    location_based_avoided_kg: number
    market_based_avoided_kg: number
  }
  cfe_247_matching: {
    baseline: CarbonCfeBlock
    controlled: CarbonCfeBlock
    cfe_247_uplift_pct_points: number
    temporal_gap_reduction_pct_points: number
    additional_matched_cfe_kwh: number
  }
  consequential_mef: {
    baseline_emissions_kg: number
    controlled_emissions_kg: number
    avoided_emissions_kg: number
    reduction_pct: number | null
  }
  lifecycle_payback: Record<string, unknown> | null
  reconciliation: {
    all_balances_reconciled: boolean
    separation_notice: string
  }
}

// ── P13: Battery Degradation & LCOS Wear Cost ────────────────────────────────

export type BatteryChemistry = 'LFP' | 'NMC' | 'NCA' | 'LTO'

export interface BatteryDegradationRequest {
  simulation_id?: number | null
  soc_series?: number[]
  dt_hours?: number
  capacity_kwh?: number
  chemistry?: BatteryChemistry
  chemistry_overrides?: Record<string, number>
  ambient_temp_c?: number | number[]
  reference_temp_c?: number
  initial_soh?: number
  eol_soh?: number
  horizon_years?: number
  capex_eur?: number
  capex_eur_per_kwh?: number
  replacement_cost_eur?: number
  annual_opex_eur?: number
  charging_price_eur_per_mwh?: number
  round_trip_efficiency?: number
  discount_rate?: number
  project_life_years?: number
  residual_value_eur?: number
  annual_discharged_kwh?: number
}

export interface RainflowCycle {
  dod: number
  mean_soc: number
  weight: number
  count: number
}

export interface SohTrajectoryPoint {
  year: number
  soh: number
  usable_capacity_kwh: number
  cumulative_fade: number
  internal_resistance_factor: number
  eol_reached: boolean
}

export interface BatteryDegradationResponse {
  source_simulation_id: number | null
  rainflow: {
    cycles: RainflowCycle[]
    equivalent_full_cycles: number
    full_cycle_count: number
    half_cycle_count: number
    total_cycle_count: number
    max_dod: number
    mean_dod: number
    excursion_reconciled: boolean
  }
  aging: {
    chemistry: string
    capacity_kwh: number
    mean_temp_c: number
    mean_soc: number
    peak_c_rate: number
    energy_throughput_kwh: number
    fade_calendar: number
    fade_cycle: number
    total_fade: number
    final_soh: number
    eol_soh: number
    eol_years: number | null
    annualized_fade_rate: number
  }
  soh_trajectory: SohTrajectoryPoint[]
  economics: {
    capex_eur: number
    cycling_wear_cost_eur: number
    cycle_life_fraction_consumed: number
    marginal_wear_cost_eur_per_kwh: number | null
    marginal_wear_cost_eur_per_mwh: number | null
    lcos_eur_per_mwh: number | null
    lcos_eur_per_kwh: number | null
    effective_life_years: number
  }
  summary: {
    chemistry: string
    equivalent_full_cycles: number
    fade_calendar: number
    fade_cycle: number
    total_fade: number
    final_soh: number
    eol_years: number | null
    internal_resistance_factor: number
    marginal_wear_cost_eur_per_kwh: number | null
    marginal_wear_cost_eur_per_mwh: number | null
    lcos_eur_per_mwh: number | null
    lcos_eur_per_kwh: number | null
  }
  audit_receipt: {
    standards: string[]
    all_checks_reconciled: boolean
  }
}

// ── P15: Capacity Sweep & Sensitivity Grid ───────────────────────────────────

export interface CapacitySweepRequest {
  environment_id?: number | null
  load_kw: number[]
  pv_unit_profile_kw_per_kwp: number[]
  pv_capacities_kwp?: number[]
  bess_capacities_kwh?: number[]
  pv_min_kwp?: number
  pv_max_kwp?: number
  pv_steps?: number
  bess_min_kwh?: number
  bess_max_kwh?: number
  bess_steps?: number
  import_tariff_eur_per_kwh?: number | number[]
  export_tariff_eur_per_kwh?: number | number[]
  demand_charge_eur_per_kw_year?: number
  dt_hours?: number
  pv_capex_eur_per_kwp?: number
  bess_capex_eur_per_kwh?: number
  pv_opex_pct_capex?: number
  bess_opex_pct_capex?: number
  bess_c_rate?: number
  bess_eta_charge?: number
  bess_eta_discharge?: number
  bess_soc_min?: number
  bess_soc_max?: number
  bess_soc_init?: number
  discount_rate?: number
  lifetime_years?: number
}

export interface CapacitySweepCell {
  pv_kwp: number
  bess_kwh: number
  pv_index?: number
  bess_index?: number
  capex_eur: number
  annual_opex_eur: number
  annual_energy_cost_eur: number
  annualized_total_cost_eur: number
  annual_energy_savings_eur: number
  annual_net_savings_eur: number
  annualized_cost_savings_eur: number
  payback_years: number | null
  npv_eur: number
  self_sufficiency_pct: number
  self_consumption_pct: number
  peak_import_kw: number
  annual_import_kwh: number
  annual_export_kwh: number
  annual_pv_kwh: number
}

export interface CapacitySweepResponse {
  source_environment_id: number | null
  methodology: string
  horizon_steps: number
  dt_hours: number
  annualization_factor: number
  pv_capacities_kwp: number[]
  bess_capacities_kwh: number[]
  grid_shape: { pv_count: number; bess_count: number }
  baseline: CapacitySweepCell
  optimal: CapacitySweepCell & { pv_index: number; bess_index: number }
  baseline_delta: {
    annualized_cost_savings_eur: number
    annualized_cost_reduction_pct: number
    annual_energy_cost_savings_eur: number
    peak_import_reduction_kw: number
    self_sufficiency_gain_pct_points: number
    npv_eur: number
    payback_years: number | null
  }
  matrices: {
    annualized_total_cost_eur: number[][]
    payback_years: (number | null)[][]
    self_sufficiency_pct: number[][]
    peak_import_kw: number[][]
    npv_eur: number[][]
  }
  grid: CapacitySweepCell[]
  tornado_sensitivity: {
    base_npv: number
    tornado: {
      parameter: string
      low_npv: number
      high_npv: number
      base_npv: number
    }[]
  }
}

// ── P16: Conformal Day-Ahead Price Forecasting ───────────────────────────────

export type ConformalMethod = 'split' | 'aci' | 'rolling'
export type ConformalMode = 'symmetric' | 'asymmetric' | 'cqr'

export interface ConformalBessArbitrageConfig {
  capacity_kwh: number
  max_charge_kw: number
  max_discharge_kw: number
  soc_min?: number
  soc_max?: number
  soc_init?: number
  eta_ch?: number
  eta_dis?: number
  dt_hours?: number
  degradation_eur_per_kwh?: number
  enforce_terminal_soc?: boolean
}

export interface ConformalPriceForecastRequest {
  method?: ConformalMethod
  mode?: ConformalMode
  alpha?: number
  y_cal?: number[]
  y_hat_cal?: number[]
  y_hat_lo_cal?: number[]
  y_hat_hi_cal?: number[]
  cal_hours?: number[]
  y_hat_test?: number[]
  y_hat_lo_test?: number[]
  y_hat_hi_test?: number[]
  test_hours?: number[]
  y_test?: number[]
  y_actual?: number[]
  y_hat?: number[]
  y_hat_lo?: number[]
  y_hat_hi?: number[]
  hours?: number[]
  gamma?: number
  alpha_init?: number
  window_size?: number
  decay?: number
  update_lag?: number
  initial_half_width?: number
  initial_calibration_y?: number[]
  initial_calibration_y_hat?: number[]
  stratify_by_hour?: boolean
  min_bucket_samples?: number
  price_floor?: number
  price_cap?: number
  bess?: ConformalBessArbitrageConfig | null
}

export interface ConformalIntervalDiagnostics {
  n_samples: number
  alpha: number
  target_coverage: number
  picp: number
  miscoverage_rate: number
  ace: number
  mean_width: number
  median_width: number
  pinaw: number | null
  winkler_score: number
  mae?: number
  rmse?: number
}

export interface ConformalPriceForecastResponse {
  method: ConformalMethod
  conformal: {
    mode: string
    alpha: number
    target_coverage: number
    lower?: number[]
    point?: number[]
    upper?: number[]
    width?: number[]
    predictions?: {
      n_steps: number
      lower: number[]
      point: number[]
      upper: number[]
      width: number[]
    } | null
    empirical_coverage?: number
  }
  diagnostics: ConformalIntervalDiagnostics | null
  bess_arbitrage: {
    point_schedule: {
      point_profit_eur: number
      worst_case_profit_eur: number
      realized_profit_eur: number | null
      throughput_kwh: number
    }
    robust_schedule: {
      point_profit_eur: number
      worst_case_profit_eur: number
      realized_profit_eur: number | null
      throughput_kwh: number
    }
    summary: {
      worst_case_dominance_margin_eur: number
      robust_worst_case_non_negative: boolean
      expected_opportunity_cost_eur: number
      throughput_reduction_kwh: number
      oracle_profit_eur: number | null
      realized_profit_delta_eur: number | null
    }
  } | null
}

// ── P17: Weather-Normalised IPMVP M&V & EnPI ─────────────────────────────────

export type IpmvpModelType = '2P' | '3P_H' | '3P_C' | '5P'
export type IpmvpGranularity = 'monthly' | 'hourly'

export interface IpmvpMvRequest {
  baseline_temp_c: number[]
  baseline_energy_kwh: number[]
  reporting_temp_c: number[]
  reporting_energy_kwh: number[]
  model_type?: IpmvpModelType
  granularity?: IpmvpGranularity
  balance_temp_heat_c?: number
  balance_temp_cool_c?: number
  candidate_temps_c?: number[]
  grid_step_c?: number
  confidence_level_pct?: number
  t_stat?: number
  non_routine_adjustments_kwh?: number[]
  enpi_denominator?: number
  anomaly_threshold_kwh?: number
  min_consecutive_steps?: number
}

export interface IpmvpMvResponse {
  standard_references: string[]
  granularity: IpmvpGranularity
  model_type: IpmvpModelType
  baseline_model: {
    model_type: IpmvpModelType
    parameter_count: number
    coefficients: Record<string, number | null>
    balance_temp_heat_c: number | null
    balance_temp_cool_c: number | null
    predicted_kwh: number[]
    residuals_kwh: number[]
    baseline_total_kwh: number
  }
  ashrae14_verification: {
    r_squared: number
    rmse_kwh: number
    cv_rmse_pct: number
    nmbe_pct: number
    max_cv_rmse_pct: number
    max_abs_nmbe_pct: number
    cv_rmse_pass: boolean
    nmbe_pass: boolean
    ashrae14_compliant: boolean
    fsu_pct: number | null
    savings_statistically_significant: boolean
  }
  reporting_savings: {
    n_reporting: number
    modeled_baseline_kwh: number[]
    adjusted_baseline_kwh: number[]
    reporting_energy_kwh: number[]
    avoided_energy_kwh: number[]
    cusum_kwh: number[]
    total_adjusted_baseline_kwh: number
    total_reporting_kwh: number
    total_avoided_kwh: number
    savings_pct: number
    enpi_baseline: number
    enpi_reporting: number
    enpi_improvement_pct: number
    anomaly_detected: boolean
    anomalies: Record<string, unknown>[]
  }
  audit_summary: {
    ashrae14_compliant: boolean
    savings_statistically_significant: boolean
    total_adjusted_baseline_kwh: number
    total_reporting_kwh: number
    total_avoided_kwh: number
    savings_pct: number
    fsu_pct: number | null
    enpi_improvement_pct: number
    anomaly_detected: boolean
    anomaly_count: number
    all_reconciled: boolean
    mv_verified: boolean
  }
}

// ── P19: OpenADR 3.0 DR Event Simulator & CBL Settlement ─────────────────────

export interface OpenAdrEventDefinition {
  event_id: string
  program_id: string
  priority?: number | null
  opt_state?: 'opt_in' | 'opt_out'
  intervals: {
    start_step: number
    end_step: number
    payloads: {
      type:
        | 'IMPORT_CAPACITY_LIMIT'
        | 'EXPORT_CAPACITY_LIMIT'
        | 'LOAD_DISPATCH'
        | 'PRICE'
        | 'GHG'
      values: number[]
    }[]
  }[]
}

export interface HistoricalCblDay {
  day_id: string
  load_kw: number[]
  is_event_day?: boolean
  is_excluded?: boolean
}

export interface OpenAdrDrRequest {
  site_net_import_kw: number[]
  metered_load_kw: number[]
  events: OpenAdrEventDefinition[]
  historical_days: HistoricalCblDay[]
  event_start_step: number
  event_end_step: number
  committed_reduction_kw: number
  energy_payment_eur_per_kwh: number
  horizon?: number
  dt_hours?: number
  envelope_conflict_mode?: 'conservative_min' | 'priority'
  doe_tolerance_kw?: number
  x_days?: number
  y_days?: number
  adjustment_cap_pct?: number
  symmetric_adjustment?: boolean
  adjustment_window_steps?: number[]
  event_day_load_kw?: number[]
  use_adjusted_cbl?: boolean
  capacity_payment_eur_per_kw?: number
  under_delivery_penalty_eur_per_kwh?: number
  min_performance_ratio?: number
  program_id?: string
  event_id?: string
  ven_id?: string
}

export interface OpenAdrDrResponse {
  horizon: number
  dt_hours: number
  event_resolution: {
    import_capacity_limit_kw: (number | null)[]
    export_capacity_limit_kw: (number | null)[]
    opted_in_event_ids: string[]
    opted_out_event_ids: string[]
  }
  doe_enforcement: {
    compliant: boolean
    violation_count: number
    total_curtailed_kwh: number
    import_excess_kw: number[]
    reconciliation_ok: boolean
  }
  cbl: {
    unadjusted_cbl_kw: number[]
    adjusted_cbl_kw: number[]
    selected_day_ids: string[]
    adjustment_factor: number
    adjustment_applied: boolean
    adjustment_capped: boolean
    reconciliation_ok: boolean
  }
  mv_settlement: {
    event_start_step: number
    event_end_step: number
    event_duration_hours: number
    committed_reduction_kw: number
    committed_reduction_kwh: number
    curtailment_kw: number[]
    rebound_kw: number[]
    cbl_event_kwh: number
    metered_event_kwh: number
    verified_reduction_kwh: number
    rebound_kwh: number
    average_reduction_kw: number
    performance_ratio: number
    shortfall_kwh: number
    energy_payout_eur: number
    capacity_payout_eur: number
    gross_payout_eur: number
    penalty_eur: number
    net_payout_eur: number
    compliance_status: 'PASS' | 'PARTIAL' | 'FAIL'
    reconciliation_ok: boolean
  }
  openadr3_report: Record<string, unknown>
  reconciliation_ok: boolean
}

// ── API Functions ────────────────────────────────────────────────────────────

export async function getAnalyticsCatalog(
  options?: AnalyticsCallOptions,
): Promise<AnalyticsCatalogResponse> {
  return apiFetch<AnalyticsCatalogResponse>('/analytics/catalog', {
    token: options?.token,
    cache: 'no-store',
  })
}

export async function runCarbonAccounting(
  payload: CarbonAccountingRequest,
  options?: AnalyticsCallOptions,
): Promise<CarbonAccountingResponse> {
  return apiFetch<CarbonAccountingResponse>('/analytics/carbon', {
    method: 'POST',
    body: JSON.stringify(payload),
    token: options?.token,
    cache: 'no-store',
  })
}

export async function runBatteryDegradation(
  payload: BatteryDegradationRequest,
  options?: AnalyticsCallOptions,
): Promise<BatteryDegradationResponse> {
  return apiFetch<BatteryDegradationResponse>('/analytics/battery-degradation', {
    method: 'POST',
    body: JSON.stringify(payload),
    token: options?.token,
    cache: 'no-store',
  })
}

export async function runCapacitySweep(
  payload: CapacitySweepRequest,
  options?: AnalyticsCallOptions,
): Promise<CapacitySweepResponse> {
  return apiFetch<CapacitySweepResponse>('/analytics/capacity-sweep', {
    method: 'POST',
    body: JSON.stringify(payload),
    token: options?.token,
    cache: 'no-store',
  })
}

export async function runConformalPriceForecast(
  payload: ConformalPriceForecastRequest,
  options?: AnalyticsCallOptions,
): Promise<ConformalPriceForecastResponse> {
  return apiFetch<ConformalPriceForecastResponse>(
    '/analytics/conformal-price-forecast',
    {
      method: 'POST',
      body: JSON.stringify(payload),
      token: options?.token,
      cache: 'no-store',
    },
  )
}

export async function runIpmvpMv(
  payload: IpmvpMvRequest,
  options?: AnalyticsCallOptions,
): Promise<IpmvpMvResponse> {
  return apiFetch<IpmvpMvResponse>('/analytics/ipmvp-mv', {
    method: 'POST',
    body: JSON.stringify(payload),
    token: options?.token,
    cache: 'no-store',
  })
}

export async function runOpenAdrDrEvent(
  payload: OpenAdrDrRequest,
  options?: AnalyticsCallOptions,
): Promise<OpenAdrDrResponse> {
  return apiFetch<OpenAdrDrResponse>('/analytics/dr-event', {
    method: 'POST',
    body: JSON.stringify(payload),
    token: options?.token,
    cache: 'no-store',
  })
}
