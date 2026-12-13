/**
 * EU Regulatory Readiness & 24/7 Clean-Energy Compliance Studio API Client.
 *
 * Wraps `/api/v1/clean-energy-compliance/*` via `apiFetch`:
 * - GET  /clean-energy-compliance/sri-catalogue
 * - POST /clean-energy-compliance/epbd-sri
 * - POST /clean-energy-compliance/hourly-goo
 * - POST /clean-energy-compliance/ppa-hedge
 */

import { apiFetch } from '@/lib/api/core'

export type SriMethod = 'A' | 'B'
export type EpbdPreset = 'nl_campus' | 'se_office' | 'be_industrial'
export type HourlyGooPreset = 'nl_campus_247' | 'se_nordic_247' | 'be_industrial_247'
export type PpaHedgePreset =
  | 'pap_ppa'
  | 'baseload_ppa'
  | 'two_way_cfd_collar'
  | 'multi_contract_overlay'
export type PpaContractType = 'pay_as_produced' | 'baseload' | 'shaped' | 'pay_as_nominated'
export type PpaNegativePriceRule =
  | 'none'
  | 'zero_floor'
  | 'suspend_on_streak'
  | 'curtail_on_negative'

export interface EnvironmentHydrationInfo {
  environment_id: number
  environment_name: string
  country: string
  bidding_zone: string
  building_count: number
  total_floor_area_m2: number
  solar_pv_kw: number
  solar_pv_mw: number
  battery_power_kw: number
  battery_power_mw: number
  battery_energy_kwh: number
  battery_energy_mwh: number
  ev_charger_count: number
  notes: string[]
}

// ---------------------------------------------------------------------------
// 1. SRI Catalogue
// ---------------------------------------------------------------------------

export interface SriServiceCatalogItem {
  service_id: string
  domain: string
  name: string
  method_a: boolean
  max_level: number
  level_scores: Record<string, number>[]
}

export interface SriCatalogueResponse {
  method: SriMethod
  service_count: number
  domains: string[]
  impact_criteria: string[]
  services: Record<string, SriServiceCatalogItem>
}

export function getSriCatalogue(
  token: string,
  method: SriMethod = 'A',
): Promise<SriCatalogueResponse> {
  const qs = new URLSearchParams({ method }).toString()
  return apiFetch<SriCatalogueResponse>(
    `/clean-energy-compliance/sri-catalogue?${qs}`,
    { token, cache: 'no-store' },
  )
}

// ---------------------------------------------------------------------------
// 2. EPBD 2024/1275 SRI & Retrofit Assessment
// ---------------------------------------------------------------------------

export interface EpbdSriRequest {
  preset?: EpbdPreset
  environment_id?: number | null
  sri?: {
    method?: SriMethod
    country?: string
    building_type?: 'non_residential' | 'residential'
    climate_zone?: string | null
    service_states?: Record<string, number | { level: number; applicable: boolean }>
    excluded_domains?: string[]
  }
  epbd_compliance?: {
    country?: string | null
    building_category?: string
    assessment_year?: number
    useful_floor_area_m2?: number
    hvac_rated_output_kw?: number
    has_bacs?: boolean | null
    has_automatic_hydronic_balancing?: boolean | null
    is_solar_ready?: boolean
    has_solar_installation?: boolean
    installed_solar_kwp?: number
    parking_spaces?: number
    ev_charging_points?: number
    ev_pre_cabled_spaces?: number
    ev_ducting_spaces?: number
    is_office_building?: boolean
    on_site_fossil_co2_kg_per_m2_yr?: number
    total_primary_energy_kwh_per_m2_yr?: number
  }
  retrofits?: {
    packages: {
      package_id: string
      name?: string
      capex_eur: number
      annual_energy_savings_eur?: number
      service_upgrades: Record<string, number>
    }[]
    budget_eur?: number | null
  }
  budget_eur_override?: number | null
  assessment_year_override?: number | null
}

export interface EpbdComplianceGate {
  article: string
  status: 'compliant' | 'non_compliant' | 'upcoming' | 'exempt'
  obligation_active: boolean
  deadline_year: number | null
  compliant_now: boolean
  compliant_at_deadline: boolean
  [key: string]: unknown
}

export interface EpbdGap {
  article: string
  gate: string
  severity: 'mandatory_now' | 'upcoming'
  deadline_year: number | null
  message: string
  remediation: string
}

export interface RetrofitPackageEvaluation {
  package_id: string
  name: string
  capex_eur: number
  annual_energy_savings_eur: number
  delta_sri_pct: number
  post_upgrade_sri_pct: number
  post_upgrade_sri_class: string
  sri_points_per_1000_eur: number | null
  simple_payback_years: number | null
  applicable: boolean
  selected: boolean
}

export interface EpbdSriResponse {
  preset_used: string | null
  is_sample: boolean
  hydration: EnvironmentHydrationInfo | null
  sri: {
    method: SriMethod
    country: string
    climate_zone: string
    building_type: string
    sri_pct: number
    sri_class: string
    pillar_scores_pct: Record<string, number | null>
    impact_scores_pct: Record<string, number | null>
    domain_scores_pct: Record<string, number | null>
    applicable_service_count: number
    total_catalogue_service_count: number
  }
  epbd_compliance: {
    country: string
    building_category: string
    building_type: string
    assessment_year: number
    overall_compliant: boolean
    all_deadlines_met: boolean
    bacs: EpbdComplianceGate
    solar: EpbdComplianceGate
    ev_charging: EpbdComplianceGate
    zeb: EpbdComplianceGate
    compliance_gaps: EpbdGap[]
    remediation_actions: string[]
  } | null
  retrofit_optimization: {
    optimizer_method: string
    baseline_sri_pct: number
    baseline_sri_class: string
    ranked_packages: RetrofitPackageEvaluation[]
    optimal_portfolio: {
      budget_eur: number
      selected_package_ids: string[]
      total_capex_eur: number
      remaining_budget_eur: number
      total_annual_energy_savings_eur: number
      portfolio_simple_payback_years: number | null
      baseline_sri_pct: number
      post_retrofit_sri_pct: number
      delta_sri_pct: number
      baseline_sri_class: string
      post_retrofit_sri_class: string
      portfolio_sri_points_per_1000_eur: number | null
      post_retrofit_sri: {
        domain_scores_pct: Record<string, number | null>
      }
    } | null
  } | null
  summary: {
    sri_pct: number
    sri_class: string
    epbd_overall_compliant: boolean | null
    recommended_retrofit_ids: string[]
    post_retrofit_sri_pct: number | null
    post_retrofit_sri_class: string | null
  }
}

export function evaluateEpbdSri(
  token: string,
  payload: EpbdSriRequest,
): Promise<EpbdSriResponse> {
  return apiFetch<EpbdSriResponse>('/clean-energy-compliance/epbd-sri', {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
  })
}

// ---------------------------------------------------------------------------
// 3. 24/7 Hourly GoO / CFE Matching
// ---------------------------------------------------------------------------

export interface HourlyGooRequest {
  preset?: HourlyGooPreset
  environment_id?: number | null
  dt_hours?: number
  horizon_hours?: number
  load_sites?: {
    site_id: string
    bidding_zone: string
    load_mw: number[]
  }[]
  renewable_assets?: {
    asset_id: string
    bidding_zone: string
    generation_mw: number[]
    technology?: string
    additional?: boolean
    direct_connection?: boolean
    ppa_price_eur_mwh?: number
  }[]
  market?: {
    wholesale_price_eur_mwh?: number | number[]
    export_price_eur_mwh?: number | number[] | null
    residual_mix_gco2_kwh?: number | number[] | Record<string, number> | null
    carbon_price_eur_tco2?: number
    goo_shortfall_penalty_eur_mwh?: number
  }
  storage?: {
    bidding_zone?: string | null
    energy_capacity_mwh: number
    min_soc_mwh?: number
    initial_soc_mwh?: number | null
    max_charge_mw: number
    max_discharge_mw: number
    charge_efficiency?: number
    discharge_efficiency?: number
    retention_per_step?: number
    throughput_cost_eur_mwh?: number
    annualized_capex_eur?: number
    renewable_only_charging?: boolean
  } | null
  disable_storage?: boolean
  compliance?: {
    target_cfe_score?: number
    require_bidding_zone_match?: boolean
    require_additionality?: boolean
    rfnbo_temporal_mode?: 'hourly' | 'monthly'
    rfnbo_target_score?: number | null
  }
  include_timeseries?: boolean
}

export interface HourlyGooAssetSummary {
  asset_id: string
  technology: string
  bidding_zone: string
  additional: boolean
  direct_connection: boolean
  eligible: boolean
  ineligibility_reason: string | null
  total_generation_mwh: number
  ppa_price_eur_mwh: number
}

export interface HourlyGooResponse {
  preset_used: string | null
  is_sample: boolean
  hydration: EnvironmentHydrationInfo | null
  horizon_steps: number
  dt_hours: number
  portfolio: {
    total_load_mwh: number
    total_renewable_generation_mwh: number
    total_eligible_renewable_mwh: number
    total_ineligible_mwh: number
    ppa_fixed_cost_eur: number
    load_zones: string[]
    sites: {
      site_id: string
      bidding_zone: string
      total_load_mwh: number
      peak_load_mw: number
    }[]
    assets: HourlyGooAssetSummary[]
  }
  accounting: {
    raw_hourly_cfe_score: number
    baseline_hourly_cfe_score: number
    optimized_hourly_cfe_score: number
    cfe_uplift_pp: number
    monthly_matching_score: number
    annual_volumetric_score: number
    annual_renewable_to_load_ratio: number
    baseline_hourly_matched_mwh: number
    optimized_hourly_matched_mwh: number
    monthly_matched_mwh: number
    annual_matched_mwh: number
    baseline_unmatched_residual_mwh: number
    optimized_unmatched_residual_mwh: number
    baseline_residual_emissions_tco2: number
    optimized_residual_emissions_tco2: number
    avoided_emissions_tco2: number
    hourly_vs_monthly_greenwashing_gap_pp: number
    post_storage_hourly_vs_monthly_gap_pp: number
    hourly_vs_annual_greenwashing_gap_pp: number
    post_storage_hourly_vs_annual_gap_pp: number
    unmatched_volume_hidden_by_monthly_mwh: number
  }
  economics: {
    baseline_cost_eur: number
    optimized_cost_eur: number
    cost_savings_eur: number
    ppa_fixed_cost_eur: number
    storage_annualized_capex_eur: number
    baseline_total_portfolio_cost_eur: number
    optimized_total_portfolio_cost_eur: number
    net_abatement_cost_eur: number
    effective_mac_eur_per_tco2: number | null
    baseline_breakdown: Record<string, number>
    optimized_breakdown: Record<string, number>
  }
  storage_dispatch: {
    enabled: boolean
    bidding_zone: string | null
    renewable_only_charging: boolean
    total_charged_mwh: number
    total_discharged_mwh: number
    renewable_charged_mwh: number
    grid_charged_mwh: number
    initial_soc_mwh: number
    terminal_soc_mwh: number
  }
  compliance: {
    target_cfe_score: number
    baseline_meets_cfe_target: boolean
    optimized_meets_cfe_target: boolean
    cfe_gap_to_target_baseline_pp: number
    cfe_gap_to_target_optimized_pp: number
    rfnbo_temporal_mode: 'hourly' | 'monthly'
    rfnbo_target_score: number
    rfnbo_temporal_score_optimized: number
    require_additionality: boolean
    require_bidding_zone_match: boolean
    all_contracted_assets_additional: boolean
    all_contracted_assets_zone_matched: boolean
    rfnbo_compliant: boolean
    rfnbo_non_compliance_reasons: string[]
  }
  timeseries: {
    portfolio_load_mwh: number[]
    portfolio_eligible_renewable_mwh: number[]
    baseline_unmatched_mwh: number[]
    optimized_unmatched_mwh: number[]
    storage_soc_mwh: number[]
    storage_charge_mwh: number[]
    storage_discharge_mwh: number[]
  } | null
}

export function evaluateHourlyGoo(
  token: string,
  payload: HourlyGooRequest,
): Promise<HourlyGooResponse> {
  return apiFetch<HourlyGooResponse>('/clean-energy-compliance/hourly-goo', {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
  })
}

// ---------------------------------------------------------------------------
// 4. PPA & Two-Way CfD Hedge Risk
// ---------------------------------------------------------------------------

export interface PpaHedgeContractItem {
  hedge_type: 'ppa' | 'two_way_cfd'
  strike_eur_per_mwh: number
  contract_type?: PpaContractType | null
  hedge_ratio?: number | null
  baseload_mw?: number | null
  negative_price_rule?: PpaNegativePriceRule | null
  collar_low_eur_per_mwh?: number | null
  collar_high_eur_per_mwh?: number | null
  negative_price_suspension_hours?: number | null
}

export interface PpaHedgeRequest {
  preset?: PpaHedgePreset
  environment_id?: number | null
  horizon_hours?: number
  dt_hours?: number
  generation_mw?: number[] | null
  generation_kw?: number[] | null
  spot_price_eur_per_mwh?: number[] | null
  hedge_type?: 'ppa' | 'two_way_cfd' | null
  strike_eur_per_mwh?: number | null
  contract_type?: PpaContractType | null
  hedge_ratio?: number | null
  baseload_mw?: number | null
  negative_price_rule?: PpaNegativePriceRule | null
  collar_low_eur_per_mwh?: number | null
  collar_high_eur_per_mwh?: number | null
  negative_price_suspension_hours?: number | null
  contracts?: PpaHedgeContractItem[] | null
  bucket_steps?: number | null
  confidence_level?: number
}

export interface RenewableCaptureMetrics {
  n_steps: number
  dt_hours: number
  total_generation_mwh: number
  merchant_revenue_eur: number
  baseload_price_eur_per_mwh: number
  capture_price_eur_per_mwh: number | null
  capture_rate: number | null
  cannibalization_discount_eur_per_mwh: number | null
  profile_risk_cost_eur: number
  negative_price_threshold_eur_per_mwh: number
  negative_price_steps: number
  negative_price_hours: number
  negative_price_generation_mwh: number
  negative_price_generation_share: number
  max_negative_streak_steps: number
  max_negative_streak_hours: number
  negative_streak_count: number
  suspended_step_count: number
  suspended_generation_mwh: number
}

export interface PpaHedgeResponse {
  preset_used: string | null
  is_sample: boolean
  hydration: EnvironmentHydrationInfo | null
  n_steps: number
  dt_hours: number
  bucket_steps: number
  n_buckets: number
  has_partial_final_bucket: boolean
  confidence_level: number
  total_merchant_revenue_eur: number
  total_hedged_revenue_eur: number
  total_hedge_settlement_eur: number
  merchant_mean_bucket_eur: number
  hedged_mean_bucket_eur: number
  merchant_std_bucket_eur: number
  hedged_std_bucket_eur: number
  merchant_variance_bucket_eur2: number
  hedged_variance_bucket_eur2: number
  variance_reduction_pct: number | null
  merchant_var95_eur: number
  hedged_var95_eur: number
  var95_uplift_eur: number
  merchant_cvar95_eur: number
  hedged_cvar95_eur: number
  cvar95_uplift_eur: number
  cashflow_reconciled: boolean
  merchant_bucket_cashflows_eur: number[]
  hedged_bucket_cashflows_eur: number[]
  settlement_summary: Record<string, unknown> | Record<string, unknown>[] | null
  capture_metrics: RenewableCaptureMetrics
}

export function evaluatePpaHedge(
  token: string,
  payload: PpaHedgeRequest,
): Promise<PpaHedgeResponse> {
  return apiFetch<PpaHedgeResponse>('/clean-energy-compliance/ppa-hedge', {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
  })
}
