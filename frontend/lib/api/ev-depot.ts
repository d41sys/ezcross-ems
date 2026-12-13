import { apiFetch } from '@/lib/api/core'

// ─── Shared DB hydration context ────────────────────────────────────────────

export interface EvDepotHydrationContext {
  data_source: 'environment_db' | 'user_input' | 'mixed'
  environment_id: number | null
  environment_name: string | null
  ev_charger_count: number
  ev_charger_total_kw: number
  battery_count: number
  battery_capacity_kwh: number
  battery_power_kw: number
  lec_transformer_capacity_kw: number | null
  hydration_notes: string[]
}

// ─── Fleet Smart-Charging & V2G Simulation ──────────────────────────────────

export type EvDepotStrategy = 'edf' | 'llf' | 'price_v2g'

export interface EvDepotSessionInput {
  session_id: string
  vehicle_id?: string | null
  battery_capacity_kwh: number
  arrival_soc: number
  target_soc: number
  min_soc?: number
  v2g_min_soc?: number | null
  p_charge_max_kw?: number | null
  p_v2g_max_kw?: number
  eta_charge?: number
  eta_discharge?: number
  cc_cv_knee_soc?: number
  cv_end_power_fraction?: number
  arrival_step: number
  departure_step: number
}

export interface EvDepotSimulationRequest {
  environment_id?: number | null
  horizon_steps?: number | null
  timestep_hours?: number
  strategy?: EvDepotStrategy
  v2g_enabled?: boolean | null
  p_site_max_kw?: number | number[] | null
  base_load_kw?: number | number[]
  price_eur_per_kwh?: number | number[]
  export_price_eur_per_kwh?: number | number[] | null
  v2g_degradation_cost_eur_per_kwh?: number
  peak_shaving_target_kw?: number | null
  sessions: EvDepotSessionInput[]
}

export interface OcppSchedulePeriod {
  start_step: number
  start_period_seconds: number
  limit_kw: number
}

export interface OcppChargingProfile {
  profile_purpose: string
  stack_level: number
  charging_rate_unit: string
  timestep_seconds: number
  charging_schedule_periods: OcppSchedulePeriod[]
}

export interface EvDepotSessionResult {
  session_id: string
  vehicle_id: string
  arrival_step: number
  departure_step: number
  battery_capacity_kwh: number
  arrival_soc: number
  target_soc: number
  departure_soc: number
  min_observed_soc: number
  max_observed_soc: number
  target_reachable: boolean
  target_met: boolean
  unserved_energy_kwh: number
  unserved_grid_energy_kwh: number
  grid_charge_kwh: number
  v2g_discharge_kwh: number
  delta_soc_kwh: number
  expected_delta_soc_kwh: number
  energy_balance_error_kwh: number
  energy_reconciled: boolean
  energy_cost_eur: number
  v2g_revenue_eur: number
  net_cost_eur: number
  v2g_floor_respected: boolean
  charging_schedule_periods: OcppSchedulePeriod[]
}

export interface EvDepotStrategyResult {
  strategy: string
  v2g_enabled: boolean
  horizon_steps: number
  timestep_hours: number
  total_sessions: number
  fully_charged_sessions: number
  departure_fulfillment_rate: number
  total_unserved_kwh: number
  total_unserved_grid_kwh: number
  total_grid_charge_kwh: number
  total_v2g_discharge_kwh: number
  total_net_grid_energy_kwh: number
  total_delta_soc_kwh: number
  total_expected_delta_soc_kwh: number
  fleet_energy_balance_error_kwh: number
  energy_reconciled: boolean
  peak_fleet_load_kw: number
  peak_v2g_discharge_kw: number
  peak_total_site_load_kw: number
  max_site_cap_excess_kw: number
  site_cap_respected: boolean
  v2g_floor_respected: boolean
  total_energy_cost_eur: number
  v2g_revenue_eur: number
  net_charging_cost_eur: number
  p_fleet_charge_kw: number[]
  p_fleet_discharge_kw: number[]
  p_fleet_net_kw: number[]
  p_total_site_kw: number[]
  p_site_available_kw: number[]
  charging_schedule_periods: OcppSchedulePeriod[]
  ocpp_charging_profile: OcppChargingProfile
  session_results: EvDepotSessionResult[]
}

export interface EvDepotComparisonDelta {
  peak_reduction_kw: number
  peak_reduction_pct: number
  peak_fleet_reduction_kw: number
  peak_fleet_reduction_pct: number
  cost_savings_eur: number
  cost_savings_pct: number
  unserved_energy_reduction_kwh: number
  fulfillment_gain_pct: number
  baseline_site_cap_respected: boolean
  smart_site_cap_respected: boolean
  both_energy_reconciled: boolean
}

export interface EvDepotSimulationResponse {
  hydration: EvDepotHydrationContext
  baseline_strategy: 'uncontrolled'
  smart_strategy: EvDepotStrategy
  horizon_steps: number
  timestep_hours: number
  p_site_max_kw: number[]
  base_load_kw: number[]
  price_eur_per_kwh: number[]
  baseline: EvDepotStrategyResult
  smart: EvDepotStrategyResult
  comparison: EvDepotComparisonDelta
  energy_reconciled: boolean
  site_cap_respected: boolean
}

// ─── AFIR Corridor Hub & BESS Booster Sizing ────────────────────────────────

export type AfirCorridorTier = 'ten_t_core' | 'ten_t_comprehensive'
export type AfirMilestoneYear = 2025 | 2027 | 2030 | 2035
export type AfirPowerSharingMode = 'fair' | 'proportional' | 'priority'

export interface AfirDispenserInput {
  dispenser_id: string
  dispenser_type?: 'ldv_fast' | 'hdv_ccs' | 'hdv_mcs' | 'overnight_hdv'
  rated_kw: number
  compatible_classes?: ('ldv' | 'hdv_ccs' | 'hdv_mcs' | 'hdv_overnight')[]
}

export interface AfirSessionInput {
  session_id: string
  vehicle_class?: 'ldv' | 'hdv_ccs' | 'hdv_mcs' | 'hdv_overnight'
  arrival_step: number
  departure_step: number
  battery_capacity_kwh: number
  arrival_soc: number
  target_soc: number
  max_charge_kw: number
  taper_start_soc?: number
  taper_end_power_fraction?: number
  priority?: number
}

export interface AfirBoosterSizingRequest {
  environment_id?: number | null
  charging_demand_kw?: number[] | null
  dispensers?: AfirDispenserInput[] | null
  sessions?: AfirSessionInput[] | null
  horizon_steps?: number | null
  dt_hours?: number
  power_sharing_mode?: AfirPowerSharingMode
  grid_import_cap_kw?: number | null
  grid_import_cap_profile_kw?: number[] | null
  grid_export_cap_kw?: number
  spot_price_eur_per_kwh?: number | number[]
  export_price_eur_per_kwh?: number | number[] | null
  pv_generation_kw?: number | number[] | null
  peak_demand_charge_eur_per_kw?: number
  voll_eur_per_kwh?: number
  curtailment_cost_eur_per_kwh?: number
  auto_size_bess?: boolean
  bess_capacity_kwh?: number | null
  bess_power_kw?: number | null
  bess_charge_power_kw?: number | null
  bess_discharge_power_kw?: number | null
  max_bess_capacity_kwh?: number
  charge_to_discharge_power_ratio?: number
  min_c_rate?: number | null
  max_c_rate?: number | null
  soc_min_fraction?: number
  soc_max_fraction?: number
  initial_soc_fraction?: number | null
  terminal_soc_min_fraction?: number | null
  terminal_soc_max_fraction?: number | null
  charge_efficiency?: number
  discharge_efficiency?: number
  degradation_cost_eur_per_kwh?: number
  bess_capex_eur_per_kwh?: number
  bess_power_capex_eur_per_kw?: number
  bess_fixed_opex_eur_per_kw_year?: number
  grid_upgrade_capex_eur?: number | null
  grid_upgrade_capex_eur_per_kw?: number | null
  grid_upgrade_deferral_years?: number | null
  project_lifetime_years?: number
  discount_rate?: number
  annualization_factor?: number | null
  corridor_tier?: AfirCorridorTier
  milestone_year?: AfirMilestoneYear
  ldv_chargers_kw?: number[] | null
  hdv_chargers_kw?: number[] | null
  safe_parking_chargers_kw?: number[] | null
  evaluate_ldv?: boolean | null
  evaluate_hdv?: boolean | null
  evaluate_safe_parking?: boolean | null
  require_mcs?: boolean
  min_mcs_points?: number | null
  include_timeseries?: boolean
}

export interface AfirUpgradeRecommendation {
  rule_id: string | null
  vehicle_class: string | null
  additional_qualifying_points: number
  min_point_kw: number
  additional_nameplate_kw: number
  additional_hub_power_kw: number
  summary: string
}

export interface AfirRuleAssessment {
  rule_id: string
  article: string
  vehicle_class: string
  required_pool_kw: number
  installed_pool_kw: number
  effective_pool_kw: number
  nameplate_power_deficit_kw: number
  pool_power_deficit_kw: number
  required_high_power_points: number
  min_point_kw: number
  installed_high_power_points: number
  point_count_deficit: number
  compliant: boolean
  upgrade_recommendation: AfirUpgradeRecommendation
}

export interface AfirMilestoneRoadmapItem {
  milestone_year: number
  overall_compliant: boolean
  total_required_pool_kw: number
  total_installed_pool_kw: number
  hub_power_ceiling_deficit_kw: number
  non_compliant_rules: string[]
}

export interface AfirComplianceReport {
  corridor_tier: string
  milestone_year: number
  overall_compliant: boolean
  rules: AfirRuleAssessment[]
  total_installed_pool_kw: number
  total_required_pool_kw: number
  hub_simultaneous_power_kw: number | null
  hub_power_ceiling_deficit_kw: number
  mcs_capable_points: number
  mcs_ready: boolean
  upgrade_recommendations: AfirUpgradeRecommendation[]
  milestone_roadmap: AfirMilestoneRoadmapItem[]
}

export interface AfirBoosterEconomics {
  bess_capex_eur: number
  annual_opex_eur: number
  annual_operational_savings_eur: number
  annual_net_cashflow_eur: number
  avoided_grid_upgrade_pv_eur: number
  net_initial_capex_eur: number
  bess_only_npv_eur: number
  total_npv_eur: number
  simple_payback_years: number | null
  discounted_payback_years: number | null
  project_lifetime_years: number
  discount_rate: number
  annualization_factor: number
}

export interface AfirDispatchTimeseries {
  grid_import_kw: number[]
  grid_export_kw: number[]
  bess_charge_kw: number[]
  bess_discharge_kw: number[]
  soc_kwh: number[]
  soc_fraction: number[]
  unserved_charging_kw: number[]
  pv_curtailed_kw: number[]
  shadow_price_eur_per_kwh: number[]
}

export interface AfirBessDispatchSummary {
  costs: {
    energy_cost_eur: number
    export_revenue_eur: number
    peak_demand_cost_eur: number
    degradation_cost_eur: number
    shortage_cost_eur: number
    curtailment_cost_eur: number
    total_cost_eur: number
  }
  energy_summary: {
    total_demand_kwh: number
    total_pv_kwh: number
    total_pv_curtailed_kwh: number
    total_grid_import_kwh: number
    total_grid_export_kwh: number
    total_bess_charge_kwh: number
    total_bess_discharge_kwh: number
    total_bess_losses_kwh: number
    total_unserved_kwh: number
    peak_grid_import_kw: number
    initial_soc_kwh: number
    terminal_soc_kwh: number
    equivalent_full_cycles: number
  }
  baseline: {
    energy_cost_eur: number
    export_revenue_eur: number
    peak_demand_cost_eur: number
    shortage_cost_eur: number
    curtailment_cost_eur: number
    total_cost_eur: number
    peak_grid_import_kw: number
    total_unserved_kwh: number
  }
  savings: {
    total_savings_eur: number
    energy_and_export_savings_eur: number
    peak_demand_savings_eur: number
    shortage_savings_eur: number
    idle_bess_feasible: boolean
  }
  solver_diagnostics: {
    horizon_steps: number
    dt_hours: number
    renormalization_count: number
    peak_search_iterations: number
    max_power_balance_residual_kw: number
    max_soc_balance_residual_kwh: number
  }
  timeseries: AfirDispatchTimeseries | null
}

export interface AfirBessSizingSummary {
  feasible: boolean
  infeasibility_reason: string | null
  min_bess_power_kw: number
  min_bess_charge_power_kw: number
  min_bess_capacity_kwh: number | null
  usable_bess_capacity_kwh: number | null
  c_rate_at_peak: number | null
  duration_hours: number | null
  baseline_unserved_kwh: number
  sized_unserved_kwh: number
  avoided_grid_upgrade_kw: number
  binary_search_iterations: number
  economics: AfirBoosterEconomics
}

export interface AfirBoosterBaselineDelta {
  grid_only_unserved_kwh: number
  booster_unserved_kwh: number
  unserved_energy_avoided_kwh: number
  grid_only_peak_import_kw: number
  booster_peak_import_kw: number
  peak_grid_import_avoided_kw: number
  avoided_grid_upgrade_kw: number
  horizon_total_savings_eur: number
  horizon_peak_demand_savings_eur: number
  horizon_shortage_savings_eur: number
  annual_operational_savings_eur: number
  bess_capex_eur: number
  avoided_grid_upgrade_pv_eur: number
  total_npv_eur: number
  simple_payback_years: number | null
  discounted_payback_years: number | null
  afir_compliant_without_booster: boolean
  afir_compliant_with_booster: boolean
  afir_unlocked_by_booster: boolean
  milestone_year: number
}

export interface AfirBoosterSizingResponse {
  hydration: EvDepotHydrationContext
  horizon_steps: number
  dt_hours: number
  charging_demand_kw: number[]
  grid_import_cap_kw: number[]
  baseline_delta: AfirBoosterBaselineDelta
  afir_compliance_without_booster: AfirComplianceReport
  afir_compliance_with_booster: AfirComplianceReport
  bess_sizing: AfirBessSizingSummary | null
  bess_dispatch: AfirBessDispatchSummary | null
  session_simulation: Record<string, unknown> | null
}

// ─── API Client Functions ───────────────────────────────────────────────────

export function simulateEvDepot(
  token: string,
  data: EvDepotSimulationRequest,
): Promise<EvDepotSimulationResponse> {
  return apiFetch<EvDepotSimulationResponse>('/ev-depot/simulate', {
    method: 'POST',
    token,
    body: JSON.stringify(data),
    cache: 'no-store',
  })
}

export function sizeAfirBooster(
  token: string,
  data: AfirBoosterSizingRequest,
): Promise<AfirBoosterSizingResponse> {
  return apiFetch<AfirBoosterSizingResponse>('/ev-depot/afir-booster-sizing', {
    method: 'POST',
    token,
    body: JSON.stringify(data),
    cache: 'no-store',
  })
}
