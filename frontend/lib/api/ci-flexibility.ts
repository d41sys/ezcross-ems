import { apiFetch } from '@/lib/api/core'

export interface HydratedEnvironmentMetadata {
  environment_id: number
  environment_name: string
  country: string
  transformer_capacity_kw: number | null
  solar_pv_kw: number
  battery_capacity_kwh: number
  battery_power_kw: number
  default_emission_factor_kg_per_kwh: number
  applied_fields: string[]
}

// ---------------------------------------------------------------------------
// 1. Industrial Batch DAG DR
// ---------------------------------------------------------------------------

export interface IndustrialBatchJobInput {
  job_id: string
  duration_steps: number
  power_kw: number | number[]
  release_step: number
  deadline_step: number
  predecessors?: string[]
  interruptible?: boolean
  shed_compensation_eur_per_mwh?: number
}

export interface IndustrialDREventInput {
  event_id: string
  start_step: number
  end_step: number
  incentive_eur_per_mwh: number
  target_shed_kw?: number | null
}

export interface IndustrialBatchDRRequest {
  environment_id?: number | null
  dt_hours?: number
  electricity_price_eur_per_mwh: number[]
  base_load_kw?: number[] | null
  p_site_max_kw?: number | number[] | null
  grid_ef_kg_per_kwh?: number | number[] | null
  carbon_price_eur_per_tco2?: number
  peak_tariff_eur_per_kw?: number
  jobs: IndustrialBatchJobInput[]
  dr_events?: IndustrialDREventInput[]
}

export interface IndustrialScheduleRun {
  mode: string
  schedule: Record<string, number | null>
  job_results: Array<Record<string, unknown>>
  schedule_feasible: boolean
  violations: string[]
  batch_load_kw: number[]
  total_load_kw: number[]
  batch_energy_kwh: number
  shed_energy_kwh: number
  total_site_energy_kwh: number
  peak_demand_kw: number
  energy_cost_eur: number
  carbon_cost_eur: number
  peak_tariff_cost_eur: number
  shed_compensation_eur: number
  dr_incentive_eur: number
  total_cost_eur: number
  net_cost_eur: number
  co2_kg: number
  scheduled_job_count: number
  shed_job_count: number
  topological_order: string[]
  critical_path_jobs: string[]
}

export interface IndustrialDREventResult {
  event_id: string
  start_step: number
  end_step: number
  incentive_eur_per_mwh: number
  target_shed_kw: number | null
  curtailed_energy_kwh: number
  eligible_curtailed_energy_kwh: number
  peak_shed_kw: number
  incentive_eur: number
}

export interface IndustrialBatchDRResponse {
  baseline: IndustrialScheduleRun
  optimized: IndustrialScheduleRun
  schedule_feasible: boolean
  energy_cost_savings_eur: number
  carbon_cost_savings_eur: number
  co2_reduction_kg: number
  peak_demand_reduction_kw: number
  peak_tariff_savings_eur: number
  dr_incentive_eur: number
  shed_compensation_eur: number
  net_dr_value_eur: number
  total_value_eur: number
  baseline_total_cost_eur: number
  optimized_total_cost_eur: number
  optimized_gross_cost_eur: number
  baseline_batch_energy_kwh: number
  optimized_batch_energy_kwh: number
  shed_batch_energy_kwh: number
  energy_reconciled: boolean
  cost_reconciled: boolean
  shifted_job_count: number
  shed_job_count: number
  dr_event_results: IndustrialDREventResult[]
  hydrated_from_environment: HydratedEnvironmentMetadata | null
}

// ---------------------------------------------------------------------------
// 2. HACCP Cold-Chain Refrigeration DR
// ---------------------------------------------------------------------------

export interface ColdChainDRRequest {
  environment_id?: number | null
  step_hours?: number
  t_ambient_c: number[]
  import_price_eur_per_kwh: number[]
  c_air_kwh_per_k: number
  c_product_kwh_per_k: number
  ua_wall_kw_per_k: number
  ua_air_product_kw_per_k: number
  q_cool_max_kw: number
  t_product_min_c: number
  t_product_max_c: number
  t_air_min_c?: number | null
  t_air_max_c?: number | null
  t_setpoint_c?: number | null
  t_air_init_c?: number | null
  t_product_init_c?: number | null
  refrigerant?: 'co2_r744' | 'ammonia_r717'
  pv_kw?: number | number[] | null
  export_price_eur_per_kwh?: number | number[] | null
  grid_emission_factor_kg_per_kwh?: number | number[] | null
  q_infiltration_kw?: number | number[] | null
  defrost_heat_kw?: number | number[] | null
  aux_elec_kw?: number | number[] | null
  peak_demand_charge_eur_per_kw?: number
  allow_grid_export?: boolean
  max_grid_export_kw?: number | null
  include_timeseries?: boolean
}

export interface ColdChainTimeseries {
  cop: number[]
  q_cool_kw: number[]
  q_wall_gain_kw: number[]
  t_air_c: number[]
  t_product_c: number[]
  refrig_elec_kw: number[]
  defrost_elec_kw: number[]
  aux_elec_kw: number[]
  grid_import_kw: number[]
  grid_export_kw: number[]
  pv_curtailed_kw: number[]
  energy_cost_eur: number[]
  haccp_compliant: boolean[]
}

export interface ColdChainDispatchSummary {
  total_cooling_kwh_th: number
  total_elec_kwh: number
  total_grid_import_kwh: number
  peak_grid_import_kw: number
  seasonal_cop: number
  energy_cost_eur: number
  peak_demand_cost_eur: number
  total_cost_eur: number
  total_co2_kg: number
  haccp_violation_steps: number
  haccp_compliance_pct: number
  min_product_temp_c: number
  max_product_temp_c: number
  timeseries?: ColdChainTimeseries
}

export interface ColdChainKpis {
  cost_savings_eur: number
  cost_savings_pct: number
  energy_cost_savings_eur: number
  peak_demand_cost_savings_eur: number
  elec_energy_savings_kwh: number
  grid_import_savings_kwh: number
  peak_demand_reduction_kw: number
  peak_demand_reduction_pct: number
  baseline_seasonal_cop: number
  flexible_seasonal_cop: number
  seasonal_cop_gain: number
  co2_avoided_kg: number
  baseline_haccp_compliance_pct: number
  flexible_haccp_compliance_pct: number
  thermal_battery_capacity_kwh_th: number
  terminal_product_temp_delta_c: number
  terminal_stored_cold_delta_kwh_th: number
  cost_dominance_verified: boolean
  terminal_state_verified: boolean
}

export interface ColdChainDRResponse {
  refrigerant: string
  step_count: number
  step_hours: number
  horizon_hours: number
  thermal_battery_capacity_kwh_th: number
  product_thermal_capacity_kwh_th: number
  baseline: ColdChainDispatchSummary
  flexible: ColdChainDispatchSummary
  kpis: ColdChainKpis
  hydrated_from_environment: HydratedEnvironmentMetadata | null
}

// ---------------------------------------------------------------------------
// 3. Data Center Flexibility, N+1 UPS & District Waste-Heat Recovery
// ---------------------------------------------------------------------------

export interface DatacenterWorkloadInput {
  job_id: string
  release_step: number
  deadline_step: number
  energy_kwh: number
  p_max_kw: number
}

export interface DatacenterUpsInput {
  enabled?: boolean
  capacity_kwh: number
  p_charge_max_kw?: number | null
  p_discharge_max_kw?: number | null
  eta_charge?: number
  eta_discharge?: number
  soc_min_fraction?: number
  soc_max_fraction?: number
  soc_initial_fraction?: number | null
  autonomy_minutes?: number
  critical_it_kw?: number | null
  peak_shaving_target_kw?: number | null
  cycle_degradation_eur_per_kwh?: number
}

export interface DatacenterFlexRequest {
  environment_id?: number | null
  dt_hours?: number
  base_it_kw: number[]
  ambient_temp_c: number[]
  electricity_price_eur_per_kwh: number[]
  cooling_type?: 'air' | 'liquid' | 'direct_to_chip'
  deferrable_workloads?: DatacenterWorkloadInput[]
  ups?: DatacenterUpsInput | null
  enable_waste_heat_recovery?: boolean
  p_it_max_kw?: number | null
  renewable_kw?: number[] | null
  demand_charge_eur_per_kw?: number
  carbon_price_eur_per_kg?: number
  grid_emission_factor_kg_per_kwh?: number | number[] | null
  heat_price_eur_per_kwh?: number | number[]
  t_dh_supply_c?: number | null
  capture_fraction?: number | null
  grid_renewable_share?: number
}

export interface DatacenterRunResult {
  workload_mode: string
  pue: number
  ref: number
  erf: number
  cue_kg_per_kwh: number
  wue_l_per_kwh: number
  thermal_reconciled: boolean
  electrical_reconciled: boolean
  p_it_base_kw_series: number[]
  p_it_deferrable_kw_series: number[]
  p_it_total_kw_series: number[]
  soc_kwh_series: number[]
  p_grid_import_kw_series: number[]
  peak_grid_import_kw: number
  peak_it_kw: number
  ups_enabled: boolean
  soc_reserve_min_kwh: number
  autonomy_reserve_respected: boolean
  all_slas_met: boolean
  electricity_cost_eur: number
  carbon_cost_eur: number
  demand_charge_cost_eur: number
  total_operating_cost_eur: number
  waste_heat_revenue_eur: number
  net_cost_eur: number
  kpis: Record<string, number | boolean>
}

export interface DatacenterFlexResponse {
  baseline: DatacenterRunResult
  flexible: DatacenterRunResult
  electricity_cost_savings_eur: number
  carbon_cost_savings_eur: number
  demand_charge_savings_eur: number
  cost_savings_eur: number
  waste_heat_revenue_eur: number
  net_flexibility_value_eur: number
  peak_reduction_kw: number
  peak_reduction_pct: number
  co2_reduction_kg: number
  co2_reduction_pct: number
  water_reduction_liters: number
  kpi_deltas: {
    pue_delta: number
    pue_excluding_hp_delta: number
    ref_delta: number
    erf_delta: number
    cue_delta_kg_per_kwh: number
    wue_delta_l_per_kwh: number
  }
  all_reconciled: boolean
  hydrated_from_environment: HydratedEnvironmentMetadata | null
}

// ---------------------------------------------------------------------------
// 4. Chiller Cooling TES
// ---------------------------------------------------------------------------

export interface ChillerConfigInput {
  q_max_kw_th: number
  cop_nominal?: number
  ambient_rating_c?: number | null
  ambient_cop_slope_per_c?: number | null
  min_plr?: number
  ice_cop_factor?: number
  free_cooling_enabled?: boolean
  free_cooling_max_temp_c?: number | null
  free_cooling_cop?: number | null
}

export interface TesConfigInput {
  storage_type?: 'chilled_water' | 'ice'
  capacity_kwh_th?: number
  max_charge_kw_th?: number | null
  max_discharge_kw_th?: number | null
  eta_charge?: number
  eta_discharge?: number
  standby_gain_per_hour?: number
  soc_min?: number
  soc_max?: number
  soc_init?: number | null
}

export interface ChillerTesRequest {
  environment_id?: number | null
  step_hours?: number
  cooling_demand_kw_th: number[]
  ambient_temp_c: number[]
  import_price_eur_per_kwh: number[]
  chiller: ChillerConfigInput
  tes?: TesConfigInput | null
  pv_kw?: number[] | null
  export_price_eur_per_kwh?: number | number[] | null
  emission_factor_kg_per_kwh?: number | number[] | null
  demand_charge_eur_per_kw?: number
  demand_charge_period_steps?: number | null
  allow_pv_curtailment?: boolean
}

export interface ChillerTesRunResult {
  series: {
    chiller_direct_th_kw: number[]
    free_cooling_th_kw: number[]
    tes_charge_th_kw: number[]
    tes_discharge_th_kw: number[]
    unmet_cooling_th_kw: number[]
    tes_energy_kwh_th: number[]
    tes_soc: number[]
    grid_import_kw: number[]
    grid_export_kw: number[]
    step_energy_cost_eur: number[]
  }
  kpis: {
    total_cooling_demand_kwh_th: number
    total_cooling_served_kwh_th: number
    tes_charge_kwh_th: number
    tes_discharge_kwh_th: number
    peak_grid_import_kw: number
    energy_cost_eur: number
    demand_charge_cost_eur: number
    total_cost_eur: number
    co2_emissions_kg: number
    seasonal_plant_cop: number
    rated_eseer: number
  }
  conservation: {
    max_cooling_balance_error_kw: number
    max_electrical_balance_error_kw: number
    tes_energy_balance_error_kwh_th: number
    all_balanced: boolean
  }
}

export interface ChillerTesResponse {
  config: {
    steps: number
    step_hours: number
    storage_type: 'chilled_water' | 'ice'
    effective_charge_cop_factor: number
    rated_eseer: number
    rated_iplv: number
  }
  baseline: ChillerTesRunResult
  flexible: ChillerTesRunResult
  delta: {
    cost_savings_eur: number
    cost_savings_pct: number
    energy_cost_savings_eur: number
    demand_charge_savings_eur: number
    peak_grid_import_reduction_kw: number
    peak_grid_import_reduction_pct: number
    cooling_shifted_kwh_th: number
    co2_reduction_kg: number
    unmet_cooling_reduction_kwh_th: number
    unmet_cooling_hours_reduction: number
    seasonal_plant_cop_delta: number
  }
  hydrated_from_environment: HydratedEnvironmentMetadata | null
}

// ---------------------------------------------------------------------------
// API Client Functions
// ---------------------------------------------------------------------------

export function evaluateIndustrialBatchDr(
  token: string,
  payload: IndustrialBatchDRRequest,
  options?: { signal?: AbortSignal },
): Promise<IndustrialBatchDRResponse> {
  return apiFetch<IndustrialBatchDRResponse>('/ci-flexibility/industrial-batch-dr', {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
    signal: options?.signal,
  })
}

export function evaluateColdChainDr(
  token: string,
  payload: ColdChainDRRequest,
  options?: { signal?: AbortSignal },
): Promise<ColdChainDRResponse> {
  return apiFetch<ColdChainDRResponse>('/ci-flexibility/cold-chain-dr', {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
    signal: options?.signal,
  })
}

export function evaluateDatacenterFlex(
  token: string,
  payload: DatacenterFlexRequest,
  options?: { signal?: AbortSignal },
): Promise<DatacenterFlexResponse> {
  return apiFetch<DatacenterFlexResponse>('/ci-flexibility/datacenter-flex', {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
    signal: options?.signal,
  })
}

export function evaluateChillerTes(
  token: string,
  payload: ChillerTesRequest,
  options?: { signal?: AbortSignal },
): Promise<ChillerTesResponse> {
  return apiFetch<ChillerTesResponse>('/ci-flexibility/chiller-tes', {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
    signal: options?.signal,
  })
}
