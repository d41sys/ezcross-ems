import { apiFetch } from '@/lib/api/core'

export type RevenueStackPresetId =
  | 'se_bengtsfors_3500kwh_fcr_afrr'
  | 'nl_commercial_bess_fcr_peak'
  | 'be_lec_bess_afrr_mfrr'

export type PortfolioPresetId =
  | 'se_bengtsfors_mixed_vpp'
  | 'nl_commercial_flex_pool'
  | 'be_lec_aggregated_ders'

export type VppAssetType =
  | 'bess'
  | 'flexible_load'
  | 'chp'
  | 'genset'
  | 'pv_curtailable'
  | 'wind_curtailable'
  | 'ev_fleet'
  | 'heat_pump'

export type CountryCode = 'NL' | 'SE' | 'BE'

export type RevenueStackDataSource =
  | 'database_bess_with_market_prices'
  | 'database_environment_fallback_bess'
  | 'user_supplied'
  | 'sample_preset'

export type PortfolioDataSource =
  | 'database_assets_with_entsoe_defaults'
  | 'user_supplied'
  | 'sample_preset'

export interface BessStackSpec {
  energy_capacity_kwh: number
  p_charge_max_kw: number
  p_discharge_max_kw: number
  soc_min_fraction?: number | null
  soc_max_fraction?: number | null
  soc_initial_fraction?: number | null
  soc_min_kwh?: number | null
  soc_max_kwh?: number | null
  soc_initial_kwh?: number | null
  eta_charge?: number
  eta_discharge?: number
  grid_import_limit_kw?: number | null
  grid_export_limit_kw?: number | null
}

export interface RevenueStackRequest {
  environment_id?: number | null
  sample_preset?: RevenueStackPresetId | null
  country?: CountryCode | null
  horizon_steps?: number
  dt_hours?: number
  bess?: BessStackSpec | null
  enable_fcr?: boolean
  enable_afrr?: boolean
  enable_mfrr?: boolean
  enable_da?: boolean
  enable_peak_shaving?: boolean | null
  enable_ler_recovery?: boolean
  fcr_ler_duration_h?: number
  afrr_reserve_h?: number
  mfrr_reserve_h?: number
  fcr_block_hours?: number
  enforce_fcr_blocks?: boolean
  min_bid_kw?: number
  degradation_eur_per_kwh?: number
  non_delivery_penalty_eur_per_kwh?: number
  capacity_tariff_eur_per_kw?: number | null
  peak_threshold_kw?: number | null
  da_price_eur_per_mwh?: number[] | null
  fcr_capacity_eur_per_mw_h?: number[] | null
  afrr_up_capacity_eur_per_mw_h?: number[] | null
  afrr_down_capacity_eur_per_mw_h?: number[] | null
  mfrr_up_capacity_eur_per_mw_h?: number[] | null
  mfrr_down_capacity_eur_per_mw_h?: number[] | null
  site_load_kw?: number[] | null
}

export interface BessSummary {
  energy_capacity_kwh: number
  p_charge_max_kw: number
  p_discharge_max_kw: number
  soc_min_kwh: number
  soc_max_kwh: number
  soc_initial_kwh: number
  eta_charge: number
  eta_discharge: number
  grid_import_limit_kw: number | null
  grid_export_limit_kw: number | null
  fcr_ler_duration_h: number
  fcr_block_hours: number
  strategy_mode: string
}

export interface FeasibilitySummary {
  feasible: boolean
  total_violations: number
  power_up_violations: number
  power_down_violations: number
  soc_up_violations: number
  soc_down_violations: number
  block_constancy_violations: number
  min_bid_violations: number
  min_power_up_margin_kw: number
  min_power_down_margin_kw: number
  min_soc_up_margin_kwh: number
  min_soc_down_margin_kwh: number
}

export interface SimulationSummary {
  soc_initial_kwh: number
  soc_final_kwh: number
  total_charge_kwh: number
  total_discharge_kwh: number
  total_throughput_kwh: number
  requested_activation_kwh: number
  delivered_activation_kwh: number
  shortfall_activation_kwh: number
  soc_balance_residual_kwh: number
}

export interface RevenueStackTimeseries {
  step_labels: string[]
  p_fcr_kw: number[]
  p_afrr_up_kw: number[]
  p_afrr_down_kw: number[]
  p_mfrr_up_kw: number[]
  p_mfrr_down_kw: number[]
  p_da_kw: number[]
  p_peak_shave_kw: number[]
  soc_kwh: number[]
  ler_soc_lower_kwh: number[]
  ler_soc_upper_kwh: number[]
  da_price_eur_per_mwh: number[]
  fcr_capacity_eur_per_mw_h: number[]
  site_load_kw: number[] | null
}

export interface RevenueStackResponse {
  data_source: RevenueStackDataSource
  preset_id: string | null
  environment_id: number | null
  environment_name: string | null
  country: string
  n_steps: number
  dt_hours: number
  bess_summary: BessSummary
  feasible: boolean
  energy_reconciled: boolean
  revenue_reconciled: boolean
  availability_factor: number
  fcr_capacity_eur: number
  afrr_capacity_eur: number
  afrr_energy_eur: number
  mfrr_capacity_eur: number
  mfrr_energy_eur: number
  da_arbitrage_eur: number
  ler_recovery_energy_eur: number
  peak_shaving_savings_eur: number
  gross_revenue_eur: number
  non_delivery_penalty_eur: number
  degradation_cost_eur: number
  total_costs_eur: number
  net_value_eur: number
  da_only_da_arbitrage_eur: number
  da_only_degradation_cost_eur: number
  da_only_net_value_eur: number
  stacking_uplift_eur: number
  stacking_uplift_pct: number | null
  feasibility: FeasibilitySummary
  simulation_summary: SimulationSummary
  timeseries: RevenueStackTimeseries
  notes: string[]
}

export interface VppAssetInput {
  asset_id: string
  asset_type: VppAssetType
  p_max_kw: number
  availability_prob: number
  ramp_kw_per_min: number
  response_time_s: number
  max_duration_hours: number
  marginal_activation_cost_eur_per_kwh: number
  co2_kg_per_kwh?: number
  label?: string | null
}

export interface ProductSpecOverride {
  max_response_time_s?: number | null
  full_activation_time_s?: number | null
  min_duration_hours?: number | null
  min_bid_kw?: number | null
}

export interface PortfolioPrequalificationRequest {
  environment_id?: number | null
  sample_preset?: PortfolioPresetId | null
  assets?: VppAssetInput[] | null
  confidence_level?: number
  product_specs?: Record<string, ProductSpecOverride> | null
  activation_request_kw?: number[] | null
  run_sample_activation?: boolean
  step_hours?: number
  activation_price_eur_per_kwh?: number
  capacity_price_eur_per_kw_h?: number
  penalty_eur_per_kwh?: number
  contracted_capacity_kw?: number | null
  enforce_ramp_limits?: boolean
  enforce_energy_limits?: boolean
}

export interface ExcludedAssetNote {
  asset_id: string
  name: string
  asset_type: string
  reason: string
}

export interface AssetFirmBreakdown {
  asset_id: string
  asset_type: string
  p_max_kw: number
  availability_prob: number
  expected_kw: number
  standalone_firm_kw: number
}

export interface FirmCapacityResult {
  asset_count: number
  stochastic_asset_count: number
  confidence_level: number
  method: string
  quantization_bins: number | null
  total_installed_kw: number
  expected_capacity_kw: number
  capacity_std_kw: number
  firm_capacity_kw: number
  achieved_confidence: number
  firm_capacity_ratio: number
  standalone_firm_capacity_sum_kw: number
  pooling_gain_kw: number
  n_minus_1_kw: number
  n_minus_2_kw: number
  asset_breakdown: AssetFirmBreakdown[]
}

export interface AssetProductScreening {
  asset_id: string
  asset_type: string
  p_max_kw: number
  deliverable_kw: number
  eligible: boolean
  ramp_limited: boolean
  bottlenecks: string[]
  primary_bottleneck: string | null
}

export interface ProductSpecSummary {
  max_response_time_s: number
  full_activation_time_s: number
  min_duration_hours: number
  min_bid_kw: number
}

export interface ProductPrequalificationResult {
  product: string
  spec: ProductSpecSummary
  method: string
  total_installed_kw: number
  deliverable_capacity_kw: number
  expected_deliverable_kw: number
  firm_capacity_kw: number
  achieved_confidence: number
  n_minus_1_kw: number
  n_minus_2_kw: number
  min_bid_kw: number
  meets_min_bid: boolean
  prequalified: boolean
  prequalified_capacity_kw: number
  eligible_asset_count: number
  ineligible_asset_count: number
  bottlenecks: string[]
  primary_bottleneck: string | null
  asset_results: AssetProductScreening[]
}

export interface PrequalificationResult {
  confidence_level: number
  asset_count: number
  products: Record<string, ProductPrequalificationResult>
  prequalified_products: string[]
  max_prequalified_capacity_kw: number
}

export interface DispatchStrategyReport {
  delivered_energy_kwh: number
  shortfall_energy_kwh: number
  delivery_rate: number
  capacity_revenue_eur: number
  activation_revenue_eur: number
  activation_cost_eur: number
  non_delivery_penalty_eur: number
  total_cost_and_penalty_eur: number
  net_profit_eur: number
  co2_emissions_kg: number
  max_conservation_error_kw: number
  per_asset_delivered_kwh: Record<string, number>
  per_asset_activation_cost_eur: Record<string, number>
  delivered_kw?: number[] | null
  shortfall_kw?: number[] | null
}

export interface DispatchComparison {
  activation_cost_savings_eur: number
  shortfall_reduction_kwh: number
  total_cost_and_penalty_savings_eur: number
  net_profit_gain_eur: number
  co2_delta_kg: number
}

export interface VppDispatchResult {
  step_count: number
  step_hours: number
  horizon_hours: number
  event_count: number
  contracted_capacity_kw: number
  requested_energy_kwh: number
  activation_request_kw: number[]
  merit_order: DispatchStrategyReport
  pro_rata: DispatchStrategyReport
  comparison: DispatchComparison
}

export interface PortfolioPrequalificationResponse {
  data_source: PortfolioDataSource
  preset_id: string | null
  environment_id: number | null
  environment_name: string | null
  country: string | null
  included_assets: VppAssetInput[]
  excluded_assets: ExcludedAssetNote[]
  firm_capacity: FirmCapacityResult
  prequalification: PrequalificationResult
  dispatch: VppDispatchResult | null
  notes: string[]
}

export function runAncillaryRevenueStack(
  token: string,
  payload: RevenueStackRequest,
  signal?: AbortSignal,
): Promise<RevenueStackResponse> {
  return apiFetch<RevenueStackResponse>('/ancillary-markets/revenue-stack', {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
    signal,
    cache: 'no-store',
  })
}

export function runPortfolioPrequalification(
  token: string,
  payload: PortfolioPrequalificationRequest,
  signal?: AbortSignal,
): Promise<PortfolioPrequalificationResponse> {
  return apiFetch<PortfolioPrequalificationResponse>(
    '/ancillary-markets/portfolio-prequalification',
    {
      method: 'POST',
      token,
      body: JSON.stringify(payload),
      signal,
      cache: 'no-store',
    },
  )
}
