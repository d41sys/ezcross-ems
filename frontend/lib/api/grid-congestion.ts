import { apiFetch } from '@/lib/api/core'

export interface GridEnvironmentContext {
  environment_id: number | null
  environment_name: string | null
  country: string | null
  building_count: number
  lec_transformer_capacity_kw: number | null
  solar_pv_capacity_kw: number | null
  bess_power_kw: number | null
  bess_energy_kwh: number | null
  data_source: 'environment_hydrated' | 'user_input'
  hydration_notes: string[]
}

// ---------------------------------------------------------------------------
// 1. Feeder Hosting Capacity & Volt-Var
// ---------------------------------------------------------------------------
export interface FeederBusInput {
  id: string
  p_load_kw?: number
  q_load_kvar?: number
  is_slack?: boolean
}

export interface FeederBranchInput {
  id?: string
  from_bus: string
  to_bus: string
  r_ohm?: number
  x_ohm?: number
  r_ohm_per_km?: number
  x_ohm_per_km?: number
  length_km?: number
  i_max_a?: number
  s_max_kva?: number
}

export interface FeederSpecInput {
  v_nom_kv: number
  v_slack_pu?: number
  v_min_pu?: number
  v_max_pu?: number
  s_rated_kva?: number
  slack_bus_id?: string
  buses: FeederBusInput[]
  branches: FeederBranchInput[]
}

export interface FeederProfilesInput {
  bus_loads_kw?: Record<string, number[]>
  bus_q_kvar?: Record<string, number[]>
  bus_pv_kw?: Record<string, number[]>
}

export interface VoltVarConfigInput {
  v1_pu?: number
  v2_pu?: number
  v3_pu?: number
  v4_pu?: number
  q_max_ratio?: number
}

export interface FeederHostingStudyRequest {
  environment_id?: number | null
  feeder: FeederSpecInput
  profiles: FeederProfilesInput
  dt_hours?: number
  volt_var_enabled?: boolean
  volt_var_config?: VoltVarConfigInput
  ev_power_factor?: number
  target_buses?: string[]
  include_timeseries?: boolean
}

export interface FeederBusSummaryItem {
  v_min_pu: number | null
  v_max_pu: number | null
  under_voltage_steps: number
  over_voltage_steps: number
}

export interface FeederBranchSummaryItem {
  id: string
  from_bus: string
  to_bus: string
  max_i_mag_a: number
  max_loading_pct: number | null
  loss_kwh: number
  violation_steps: number
}

export interface FeederTimeseriesPoint {
  step: number
  converged: boolean
  v_min_pu: number | null
  v_max_pu: number | null
  p_slack_kw: number | null
  p_loss_kw: number | null
  s_slack_kva: number | null
}

export interface FeederStudySummary {
  n_steps: number
  dt_hours: number
  horizon_hours: number
  all_converged: boolean
  non_converged_steps: number
  max_iterations_used: number
  mean_iterations: number
  slack_energy_kwh: number
  slack_import_kwh: number
  slack_export_kwh: number
  net_load_energy_kwh: number
  gross_load_energy_kwh: number
  pv_generation_kwh: number
  loss_kwh: number
  loss_pct: number
  q_slack_kvarh: number
  q_load_kvarh: number
  q_loss_kvarh: number
  energy_balance_error_kwh: number
  q_energy_balance_error_kvarh: number
  energy_reconciled: boolean
  v_min_pu: number | null
  v_min_bus_id: string | null
  v_min_step: number | null
  v_max_pu: number | null
  v_max_bus_id: string | null
  v_max_step: number | null
  en50160_violation_steps: number
  voltage_under_steps: number
  voltage_over_steps: number
  en50160_compliance_pct: number
  thermal_violation_steps: number
  transformer_violation_steps: number
  peak_branch_loading_pct: number | null
  peak_branch_id: string | null
  peak_branch_step: number | null
  peak_transformer_loading_pct: number | null
  peak_transformer_step: number | null
  peak_slack_kva: number
  peak_loss_kw: number
  per_bus_summary: Record<string, FeederBusSummaryItem>
  per_branch_summary: FeederBranchSummaryItem[]
  timeseries: FeederTimeseriesPoint[] | null
}

export interface BusHostingCapacityItem {
  bus_id: string
  pv_hosting_capacity_kw: number
  pv_binding_constraint: string
  pv_binding_element_id: string | null
  pv_hosting_capacity_unity_pf_kw: number
  pv_hosting_capacity_volt_var_kw: number | null
  volt_var_uplift_kw: number | null
  volt_var_uplift_pct: number | null
  ev_hosting_capacity_kw: number
  ev_binding_constraint: string
  ev_binding_element_id: string | null
}

export interface HostingCapacitySummary {
  slack_bus_id: string
  base_case_converged: boolean
  base_case_compliant: boolean
  volt_var_enabled: boolean
  ev_power_factor: number
  tol_kw: number
  buses: Record<string, BusHostingCapacityItem>
  min_pv_hosting_capacity_kw: number | null
  bottleneck_pv_bus_id: string | null
  min_ev_hosting_capacity_kw: number | null
  bottleneck_ev_bus_id: string | null
}

export interface FeederHostingBaselineDelta {
  en50160_compliance_delta_pct: number
  v_max_reduction_pu: number
  pv_hosting_uplift_kw: number
  pv_hosting_uplift_pct: number
  bottleneck_pv_unity_pf_kw: number
  bottleneck_pv_volt_var_kw: number
  energy_reconciled: boolean
}

export interface FeederHostingStudyResponse {
  environment_context: GridEnvironmentContext
  v_min_pu: number
  v_max_pu: number
  volt_var_enabled: boolean
  baseline_study: FeederStudySummary
  active_study: FeederStudySummary
  hosting_capacity: HostingCapacitySummary
  baseline_delta: FeederHostingBaselineDelta
}

// ---------------------------------------------------------------------------
// 2. GOPACS IDCONS & ATR85 / TDTR DOE
// ---------------------------------------------------------------------------
export interface GopacsOrderInput {
  order_id: string
  zone_id: string
  side: 'buy' | 'sell'
  volume_mw: number
  price_eur_per_mwh: number
  divisible?: boolean
}

export interface GopacsIdconsMtuInput {
  mtu_id?: string
  congestion_direction: 'over_injection' | 'over_consumption'
  required_relief_mw: number
  congested_zone_id?: string
  orders: GopacsOrderInput[]
  max_spread_eur_per_mwh?: number
  mtu_hours?: number
  art13_compensation_eur_per_mwh?: number
}

export interface FlexibleConnectionInput {
  site_id?: string
  baseline_net_kw: number[]
  timestep_hours?: number
  p_import_limit_kw?: number | number[]
  p_export_limit_kw?: number | number[]
  p_firm_kw?: number
  p_firm_import_kw?: number
  p_firm_export_kw?: number
  non_firm_hour_budget_fraction?: number
  art13_compensation_eur_per_mwh?: number
  include_timeseries?: boolean
}

export interface GopacsAtr85StudyRequest {
  environment_id?: number | null
  congested_zone_id?: string
  mtu_hours?: number
  max_spread_eur_per_mwh?: number | null
  art13_compensation_eur_per_mwh?: number
  timestep_hours?: number
  non_firm_hour_budget_fraction?: number
  include_timeseries?: boolean
  idcons_mtus?: GopacsIdconsMtuInput[]
  flexible_connections?: FlexibleConnectionInput[]
}

export interface GopacsMatchLeg {
  in_zone_order_id: string
  counter_order_id: string
  in_zone_id: string
  counter_zone_id: string
  in_zone_side: 'buy' | 'sell'
  counter_side: 'buy' | 'sell'
  in_zone_price_eur_per_mwh: number
  counter_price_eur_per_mwh: number
  matched_mw: number
  matched_mwh: number
  raw_spread_eur_per_mwh: number
  spread_eur_per_mwh: number
  dso_spread_cost_eur: number
}

export interface GopacsMtuResult {
  mtu_id: string
  congestion_direction: 'over_injection' | 'over_consumption'
  congested_zone_id: string
  mtu_hours: number
  required_relief_mw: number
  required_relief_mwh: number
  matched_in_zone_mw: number
  matched_counter_zone_mw: number
  net_system_imbalance_mw: number
  matched_volume_mw: number
  matched_energy_mwh: number
  dso_spread_cost_eur: number
  weighted_avg_spread_eur_per_mwh: number
  unsolved_congestion_mw: number
  unsolved_congestion_mwh: number
  art13_curtailment_mw: number
  art13_curtailment_mwh: number
  art13_compensation_eur: number
  total_dso_cost_eur: number
  market_relief_share: number
  art13_relief_share: number
  congestion_fully_solved_by_market: boolean
  matches: GopacsMatchLeg[]
  matched_by_counter_zone_mw: Record<string, number>
  system_balance_reconciled: boolean
  relief_reconciled: boolean
  cost_reconciled: boolean
  indivisible_orders_reconciled: boolean
  all_reconciled: boolean
}

export interface FlexibleConnectionResult {
  site_id: string
  total_steps: number
  timestep_hours: number
  total_hours: number
  baseline_import_kwh: number
  baseline_export_kwh: number
  delivered_import_kwh: number
  delivered_export_kwh: number
  curtailed_import_kwh: number
  curtailed_export_kwh: number
  total_curtailed_kwh: number
  voluntary_curtailed_import_kwh: number
  voluntary_curtailed_export_kwh: number
  voluntary_curtailed_kwh: number
  involuntary_curtailed_import_kwh: number
  involuntary_curtailed_export_kwh: number
  involuntary_curtailed_kwh: number
  art13_compensation_eur: number
  curtailed_steps: number
  curtailed_hours: number
  curtailed_hours_fraction: number
  non_firm_hour_budget_fraction: number
  atr85_budget_hours: number
  atr85_budget_compliant: boolean
  atr85_budget_excess_hours: number
  p_firm_import_kw: number | null
  p_firm_export_kw: number | null
  peak_baseline_import_kw: number
  peak_baseline_export_kw: number
  peak_delivered_import_kw: number
  peak_delivered_export_kw: number
  import_reconciled: boolean
  export_reconciled: boolean
  curtailment_split_reconciled: boolean
  energy_reconciled: boolean
  delivered_net_kw: number[] | null
  curtailed_import_kw: number[] | null
  curtailed_export_kw: number[] | null
}

export interface GopacsAtr85BaselineDelta {
  market_relief_mwh: number
  contractual_atr85_relief_mwh: number
  art13_mandatory_relief_mwh: number
  art13_only_baseline_cost_eur: number
  actual_total_dso_cost_eur: number
  dso_cost_vs_art13_only_savings_eur: number
  dso_cost_savings_pct: number
  all_reconciled: boolean
}

export interface GopacsAtr85StudyResponse {
  environment_context: GridEnvironmentContext
  mtu_count: number
  site_count: number
  mtu_results: GopacsMtuResult[]
  site_results: FlexibleConnectionResult[]
  total_required_relief_mwh: number
  total_gopacs_matched_mwh: number
  total_gopacs_unsolved_mwh: number
  total_gopacs_spread_cost_eur: number
  total_gopacs_art13_compensation_eur: number
  weighted_avg_gopacs_spread_eur_per_mwh: number
  max_abs_system_imbalance_mw: number
  total_doe_curtailed_mwh: number
  total_doe_voluntary_curtailed_mwh: number
  total_doe_involuntary_curtailed_mwh: number
  total_doe_art13_compensation_eur: number
  all_sites_atr85_compliant: boolean
  non_compliant_site_ids: string[]
  market_based_relief_mwh: number
  contractual_flex_relief_mwh: number
  art13_mandatory_relief_mwh: number
  total_congestion_relieved_mwh: number
  market_based_share: number
  contractual_flex_share: number
  art13_mandatory_share: number
  total_art13_compensation_eur: number
  total_dso_cost_eur: number
  all_mtus_reconciled: boolean
  all_sites_reconciled: boolean
  portfolio_relief_reconciled: boolean
  portfolio_cost_reconciled: boolean
  system_balance_reconciled: boolean
  all_reconciled: boolean
  baseline_delta: GopacsAtr85BaselineDelta
}

// ---------------------------------------------------------------------------
// 3. Hybrid Cable Pooling (PV + Wind + DC/AC BESS)
// ---------------------------------------------------------------------------
export interface CablePoolingStudyRequest {
  environment_id?: number | null
  pv_dc_kw?: number[]
  wind_ac_kw?: number[]
  pv_inverter_ac_max_kw?: number
  eta_inverter?: number
  eta_inverter_rectifier?: number
  site_load_kw?: number[]
  grid_export_limit_kw?: number | number[]
  grid_import_limit_kw?: number | number[]
  export_price_eur_per_kwh: number | number[]
  import_price_eur_per_kwh?: number | number[]
  step_hours?: number
  bess_coupling?: 'dc' | 'ac'
  bess_energy_kwh?: number
  bess_power_kw?: number
  bess_charge_power_kw?: number
  bess_discharge_power_kw?: number
  soc_min?: number
  soc_max?: number
  soc_init?: number
  eta_charge?: number
  eta_discharge?: number
  eta_dc_dc?: number
  degradation_cost_eur_per_kwh?: number
  demand_charge_eur_per_kw?: number
  export_demand_charge_eur_per_kw?: number
  grid_expansion_capex_eur_per_kw?: number
  pv_installed_kwp?: number
  wind_installed_kw?: number
  allow_grid_charging?: boolean
  allow_dc_bess_ac_charge?: boolean
  allow_economic_curtailment?: boolean
  enforce_terminal_soc?: boolean
  include_timeseries?: boolean
}

export interface CablePoolingTimeseries {
  pv_dc_kw: number[]
  pv_dc_used_kw: number[]
  pv_dc_to_inverter_kw: number[]
  pv_dc_to_bess_kw: number[]
  pv_ac_to_bus_kw: number[]
  wind_ac_kw: number[]
  wind_ac_used_kw: number[]
  site_load_kw: number[]
  bess_dc_charge_kw: number[]
  bess_dc_discharge_kw: number[]
  bess_ac_charge_kw: number[]
  bess_ac_discharge_kw: number[]
  bess_soc_kwh: number[]
  bess_soc_pct: number[]
  grid_export_kw: number[]
  grid_import_kw: number[]
  grid_export_limit_kw: number[]
  grid_import_limit_kw: number[]
  curtailed_inverter_kw: number[]
  curtailed_grid_kw: number[]
  curtailed_negative_price_kw: number[]
  pv_dc_curtailed_kw: number[]
  wind_ac_curtailed_kw: number[]
  inverter_dc_input_kw: number[]
  net_revenue_eur: number[]
}

export interface CablePoolingEnergySummary {
  pv_dc_available_mwh: number
  pv_dc_used_mwh: number
  pv_ac_to_bus_mwh: number
  pv_dc_to_bess_mwh: number
  pv_dc_clipped_recovered_mwh: number
  wind_ac_available_mwh: number
  wind_ac_used_mwh: number
  site_load_mwh: number
  grid_export_mwh: number
  grid_import_mwh: number
  bess_charged_mwh: number
  bess_discharged_mwh: number
  bess_losses_mwh: number
  curtailed_inverter_dc_mwh: number
  curtailed_inverter_ac_equiv_mwh: number
  curtailed_grid_mwh: number
  curtailed_negative_price_mwh: number
  total_curtailed_ac_equiv_mwh: number
  baseline_total_curtailed_ac_equiv_mwh: number
  curtailment_rate_pct: number
  baseline_curtailment_rate_pct: number
  recovered_curtailment_mwh: number
  recovered_curtailment_pct: number
  bess_equivalent_full_cycles: number
}

export interface CablePoolingFinancialSummary {
  export_revenue_eur: number
  import_cost_eur: number
  demand_charge_eur: number
  degradation_cost_eur: number
  hybrid_net_revenue_eur: number
  baseline_no_bess_net_revenue_eur: number
  bess_value_uplift_eur: number
  negative_price_loss_avoided_eur: number
  negative_price_curtailment_loss_avoided_eur: number
  peak_import_kw: number
  baseline_peak_import_kw: number
  peak_import_reduction_kw: number
  peak_export_kw: number
  baseline_peak_export_kw: number
}

export interface CablePoolingKpis {
  connection_utilization_pv_only_pct: number
  connection_utilization_pv_wind_pct: number
  connection_utilization_hybrid_pct: number
  connection_utilization_uplift_cable_pooling_pp: number
  connection_utilization_uplift_bess_pp: number
  effective_grid_connection_kw: number
  mean_grid_export_limit_kw: number
  pv_installed_kwp: number
  wind_installed_kw: number
  combined_renewable_peak_kw: number
  grid_connection_oversizing_ratio: number
  ac_connection_oversizing_ratio: number
  dc_ac_inverter_ratio: number
  avoided_grid_expansion_kw: number
  avoided_grid_expansion_capex_eur: number
}

export interface CablePoolingConservation {
  max_dc_bus_balance_error_kw: number
  max_ac_bus_balance_error_kw: number
  max_pv_dc_balance_error_kw: number
  max_wind_ac_balance_error_kw: number
  bess_soc_energy_balance_error_kwh: number
  power_balance_tolerance_kw: number
  soc_balance_tolerance_kwh: number
  all_balances_conserved: boolean
}

export interface CablePoolingMetadata {
  steps: number
  step_hours: number
  bess_coupling: 'dc' | 'ac'
  allow_dc_bess_ac_charge: boolean
  allow_grid_charging: boolean
  allow_economic_curtailment: boolean
  enforce_terminal_soc: boolean
  soc_init_kwh: number
  soc_final_kwh: number
  soc_min_kwh: number
  soc_max_kwh: number
}

export interface CablePoolingBaselineDelta {
  recovered_curtailment_mwh: number
  recovered_curtailment_pct: number
  curtailment_rate_delta_pct: number
  net_revenue_delta_eur: number
  negative_price_loss_avoided_eur: number
  deferred_grid_capex_eur: number
  connection_utilization_uplift_cable_pooling_pp: number
  connection_utilization_uplift_bess_pp: number
  all_conserved: boolean
}

export interface CablePoolingStudyResponse {
  environment_context: GridEnvironmentContext
  timeseries: CablePoolingTimeseries | null
  energy_summary: CablePoolingEnergySummary
  financial_summary: CablePoolingFinancialSummary
  cable_pooling_kpis: CablePoolingKpis
  conservation: CablePoolingConservation
  metadata: CablePoolingMetadata
  baseline_delta: CablePoolingBaselineDelta
}

// ---------------------------------------------------------------------------
// API Client Functions
// ---------------------------------------------------------------------------
export function runFeederHostingStudy(
  token: string,
  payload: FeederHostingStudyRequest,
): Promise<FeederHostingStudyResponse> {
  return apiFetch<FeederHostingStudyResponse>('/grid-congestion/feeder-hosting', {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
  })
}

export function runGopacsAtr85Study(
  token: string,
  payload: GopacsAtr85StudyRequest,
): Promise<GopacsAtr85StudyResponse> {
  return apiFetch<GopacsAtr85StudyResponse>('/grid-congestion/gopacs-atr85', {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
  })
}

export function runCablePoolingStudy(
  token: string,
  payload: CablePoolingStudyRequest,
): Promise<CablePoolingStudyResponse> {
  return apiFetch<CablePoolingStudyResponse>('/grid-congestion/cable-pooling', {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
  })
}
