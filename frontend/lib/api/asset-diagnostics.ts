import { apiFetch } from '@/lib/api/core'

export type SecondLifePreset = 'bengtsfors_3500kwh' | 'mixed_ev_fleet_800kwh'
export type BessThermalPreset = 'summer_peak_lfp' | 'hot_continental_nmc' | 'nordic_winter_lfp'
export type BessChemistry = 'lfp' | 'nmc_622' | 'nmc_811' | 'lto'
export type BessTmsArchitecture = 'liquid_cooled' | 'air_cooled'
export type BessHeatingMode = 'ptc' | 'heat_pump'
export type PvDiagnosticPreset =
  | 'healthy_clear_sky'
  | 'soiling_drift'
  | 'inverter_clipping'
  | 'string_outage'

export interface EnvironmentHydrationInfo {
  environment_id: number
  environment_name: string
  country: string
  hydrated_fields: string[]
}

export interface SecondLifeModuleInput {
  module_id?: string
  nominal_capacity_kwh: number
  soh: number
  internal_resistance_ohm: number
  nominal_voltage_v: number
  cycle_count?: number
  chemistry?: string
}

export interface SecondLifeRacksRequest {
  preset?: SecondLifePreset
  environment_id?: number | null
  modules?: SecondLifeModuleInput[]
  modules_per_string?: number
  min_soh_threshold?: number
  max_resistance_ohm?: number
  reference_crate?: number
  prices_eur_per_mwh?: number[]
  dt_hours?: number
  soc_min?: number
  soc_max?: number
  initial_soc?: number
  charge_efficiency?: number
  discharge_efficiency?: number
  capex_eur_per_kwh?: number
  discount_rate?: number
  eol_soh_threshold?: number
}

export interface SecondLifeRackString {
  rack_id: string
  module_ids: string[]
  module_count: number
  nominal_capacity_kwh: number
  usable_capacity_kwh: number
  stranded_capacity_kwh: number
  nominal_voltage_v: number
  effective_resistance_ohm: number
  min_soh: number
  max_soh: number
  mean_soh: number
  soh_spread: number
  max_charge_kw: number
  max_discharge_kw: number
}

export interface SecondLifeRacksResponse {
  preset_used: string | null
  is_sample_data: boolean
  environment_hydration: EnvironmentHydrationInfo | null
  binning: {
    total_input_modules: number
    qualified_module_count: number
    rejected_module_count: number
    modules_per_string: number
    num_strings: number
    unassigned_module_count: number
    binned_usable_capacity_kwh: number
    unsorted_usable_capacity_kwh: number
    unlocked_capacity_kwh: number
    capacity_gain_pct: number
    binned_stranded_capacity_kwh: number
    unsorted_stranded_capacity_kwh: number
    stranded_capacity_reduction_kwh: number
    binned_mean_soh_spread: number
    unsorted_mean_soh_spread: number
    unsorted_equal_sharing_loss_kw: number
    binned_equal_sharing_loss_kw: number
    binned_optimal_sharing_loss_kw: number
    mismatch_loss_reduction_kw: number
    binned_strings: SecondLifeRackString[]
    unsorted_strings: SecondLifeRackString[]
  }
  dispatch: {
    n_steps: number
    dt_hours: number
    flexible_cost_eur: number
    baseline_cost_eur: number
    cost_savings_eur: number
    cost_savings_pct: number
    total_discharged_kwh: number
    total_charged_kwh: number
    equivalent_full_cycles: number
    schedule: {
      soc_fraction: number[]
      charge_kw: number[]
      discharge_kw: number[]
    }
  }
  rack_sharing: {
    n_steps: number
    total_optimal_ohmic_loss_kwh: number
    total_naive_ohmic_loss_kwh: number
    total_ohmic_loss_savings_kwh: number
    ohmic_loss_savings_pct: number
    max_kkt_residual: number
    total_prevented_cutoff_events: number
  }
  economics: {
    viable: boolean
    no_go_reason?: string
    initial_soh: number
    eol_soh_threshold: number
    rul_years: number
    effective_lifetime_years: number
    lcos_eur_per_kwh: number | null
    npv_eur: number | null
    simple_payback_years?: number | null
    net_avoided_carbon_kg_co2e: number
  }
  summary: {
    num_racks: number
    usable_capacity_kwh: number
    unlocked_capacity_kwh: number
    dispatch_cost_savings_eur: number
    ohmic_loss_savings_kwh: number
    lcos_eur_per_kwh: number | null
    npv_eur: number | null
    rul_years: number
    net_avoided_carbon_kg_co2e: number
  }
}

export interface BessThermalRequest {
  preset?: BessThermalPreset
  environment_id?: number | null
  prices_eur_per_mwh?: number[]
  t_ambient_c?: number | number[]
  bess_power_kw?: number | number[]
  solar_irradiance_w_m2?: number | number[]
  dt_hours?: number
  soc_series?: number[]
  energy_capacity_kwh?: number
  p_charge_max_kw?: number
  p_discharge_max_kw?: number
  chemistry?: BessChemistry
  tms_architecture?: BessTmsArchitecture
  heating_mode?: BessHeatingMode
  baseline_cool_setpoint_c?: number
  baseline_heat_setpoint_c?: number
  t_min_c?: number
  t_max_c?: number
  include_setpoint_tradeoff?: boolean
  candidate_cool_setpoints_c?: number[]
  include_timeseries?: boolean
}

export interface BessThermalRunMetrics {
  tms_aux_kwh: number
  tms_aux_cost_eur: number
  calendar_fade_pct: number
  cycle_fade_pct: number
  capacity_fade_pct: number
  degradation_cost_eur: number
  total_tms_and_deg_cost_eur: number
  gross_rte: number
  net_rte: number
  rte_tms_penalty_pct: number
  max_cell_temp_c: number
  min_cell_temp_c: number
  min_runaway_margin_c: number
  thermal_warning_hours: number
  plating_risk_hours: number
  t_cell_c?: number[]
  t_cool_c?: number[]
  p_aux_kw?: number[]
  q_cool_kw?: number[]
  q_heat_kw?: number[]
}

export interface BessThermalSetpointRow {
  cool_setpoint_c: number
  tms_aux_kwh: number
  tms_aux_cost_eur: number
  capacity_fade_pct: number
  annualized_fade_pct: number
  degradation_cost_eur: number
  total_tms_and_deg_cost_eur: number
  net_rte: number
  max_cell_temp_c: number
}

export interface BessThermalResponse {
  preset_used: string | null
  is_sample_data: boolean
  environment_hydration: EnvironmentHydrationInfo | null
  inputs_summary: {
    chemistry: string
    tms_architecture: string
    heating_mode: string
    n_steps: number
    total_hours: number
    energy_capacity_kwh: number
  }
  baseline: BessThermalRunMetrics
  optimized: BessThermalRunMetrics
  comparison: {
    aux_kwh_saved: number
    aux_cost_savings_eur: number
    degradation_cost_savings_eur: number
    net_savings_eur: number
    net_savings_pct: number
    capacity_fade_delta_pct: number
    net_rte_delta_pct: number
  }
  setpoint_tradeoff: {
    setpoints: BessThermalSetpointRow[]
    best_static_setpoint_c: number
    best_total_cost_eur: number
  } | null
  prices_eur_per_mwh: number[]
  t_ambient_c: number[]
}

export interface PvIec61724Request {
  preset?: PvDiagnosticPreset
  environment_id?: number | null
  poa_irradiance_w_m2?: number[]
  ambient_temp_c?: number[]
  wind_speed_m_s?: number[]
  p0_kwp?: number
  dt_hours?: number
  ac_energy_kwh?: number[]
  ac_power_kw?: number[]
  measured_ac_power_kw?: number[]
  dc_energy_kwh?: number[]
  dc_power_kw?: number[]
  inverter_ac_rated_kw?: number
  inverter_efficiency?: number
  nominal_pr?: number
  u0?: number
  u1?: number
  gamma_per_c?: number
}

export interface PvIec61724Response {
  preset_used: string | null
  is_sample_data: boolean
  environment_hydration: EnvironmentHydrationInfo | null
  p0_kwp: number
  inverter_ac_rated_kw: number | null
  poa_irradiance_w_m2: number[]
  measured_ac_power_kw: number[]
  faiman: {
    cell_temp_c: number[]
    thermal_derating_factor: number[]
    weighted_avg_cell_temp_c: number | null
    mean_cell_temp_c: number
    peak_cell_temp_c: number
    min_cell_temp_c: number
    weighted_thermal_derating_factor: number | null
    mean_thermal_derating_factor: number
  }
  iec61724: {
    reference_yield_h: number
    array_yield_h: number
    final_yield_h: number
    capture_loss_h: number
    system_loss_h: number
    performance_ratio: number | null
    pr_stc_corrected: number | null
    pr_annual_corrected: number | null
    poa_irradiation_kwh_m2: number
    ac_energy_kwh_total: number
    dc_energy_kwh_total: number
    weighted_avg_cell_temp_c: number | null
    peak_cell_temp_c: number
    yield_conservation_ok: boolean
    yield_conservation_residual_h: number
  }
  clipping: {
    unclipped_ac_kw: number[]
    clipped_ac_kw: number[]
    clipping_loss_kwh: number
    clipping_loss_pct: number
    clipped_intervals: number
    unclipped_ac_energy_kwh: number
    clipped_ac_energy_kwh: number
    dc_ac_ratio: number | null
    inverter_ac_rated_kw: number
    clipping_conservation_ok: boolean
  } | null
  diagnostics: {
    fault_flags: string[]
    primary_diagnosis: 'normal' | 'soiling_drift' | 'inverter_clipping' | 'string_outage'
    expected_energy_kwh: number
    measured_energy_kwh: number
    unexplained_loss_kwh: number
    clipping_explained_loss_kwh: number
    daytime_intervals: number
    first_half_performance_index: number | null
    second_half_performance_index: number | null
    pr_drift_slope_per_interval: number | null
  }
  reconciliation: {
    yield_conservation_ok: boolean
    yield_conservation_residual_h: number
    clipping_conservation_ok: boolean
    ac_energy_reconciled: boolean
    dc_energy_reconciled: boolean
    all_checks_passed: boolean
    horizon_steps: number
    dt_hours: number
    total_hours: number
  }
}

export interface SiteValidationIssue {
  code: string
  severity: 'error' | 'warning'
  target_id: string
  message: string
}

export interface SiteValidationResponse {
  environment_id: number
  environment_name: string
  country: string
  valid: boolean
  error_count: number
  warning_count: number
  asset_count: number
  building_count: number
  grid_export_limit_kw: number | null
  issues: SiteValidationIssue[]
}

export function analyzeSecondLifeRacks(
  token: string,
  payload: SecondLifeRacksRequest,
): Promise<SecondLifeRacksResponse> {
  return apiFetch<SecondLifeRacksResponse>('/asset-diagnostics/second-life-racks', {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
  })
}

export function analyzeBessThermal(
  token: string,
  payload: BessThermalRequest,
): Promise<BessThermalResponse> {
  return apiFetch<BessThermalResponse>('/asset-diagnostics/bess-thermal', {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
  })
}

export function analyzePvIec61724(
  token: string,
  payload: PvIec61724Request,
): Promise<PvIec61724Response> {
  return apiFetch<PvIec61724Response>('/asset-diagnostics/pv-iec61724', {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
  })
}

export function validateEnvironmentSite(
  token: string,
  environmentId: number,
): Promise<SiteValidationResponse> {
  return apiFetch<SiteValidationResponse>(
    `/asset-diagnostics/site-validation/${encodeURIComponent(String(environmentId))}`,
    {
      token,
      cache: 'no-store',
    },
  )
}
