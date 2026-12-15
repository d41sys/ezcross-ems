import { apiFetch } from '@/lib/api/core'

export interface TransportHubsHydratedEnvironment {
  environment_id: number
  environment_name: string
  country: string
  latitude: number | null
  longitude: number | null
  asset_count: number
  lec_count: number
  unit_convention: string
  applied_overrides: Record<string, unknown>
  notes: string[]
}

// ---------------------------------------------------------------------------
// 1. Port Cold-Ironing OPS Microgrid (ISO/IEC/IEEE 80005 + FuelEU Maritime)
// ---------------------------------------------------------------------------

export interface PortBerthSpec {
  berth_id: string
  ops_type: 'hvsc_6_6kv' | 'hvsc_11kv' | 'lvsc' | 'none'
  max_power_kw: number
  grid_frequency_hz?: 50 | 60
  transformer_efficiency?: number
  sfc_efficiency?: number
  standby_loss_kw?: number
}

export interface PortVesselCallSpec {
  call_id: string
  berth_id: string
  vessel_type: 'container' | 'passenger' | 'roro' | 'tanker' | 'bulk' | 'other'
  gross_tonnage: number
  arrival_step: number
  departure_step: number
  berth_load_kw: number
  vessel_frequency_hz?: 50 | 60
  ops_ready?: boolean
  connect_steps?: number
  disconnect_steps?: number
}

export interface PortBessSpec {
  capacity_kwh: number
  max_charge_kw: number
  max_discharge_kw: number
  eta_charge?: number
  eta_discharge?: number
  soc_min?: number
  soc_max?: number
  soc_init?: number
  peak_shave_target_kw?: number | null
  charge_price_threshold_eur_per_kwh?: number | null
  discharge_price_threshold_eur_per_kwh?: number | null
}

export interface PortColdIroningRequest {
  environment_id?: number | null
  horizon_steps: number
  step_hours?: number
  substation_limit_kw: number
  berths: PortBerthSpec[]
  vessel_calls?: PortVesselCallSpec[]
  pv_generation_kw?: number | number[] | null
  bess?: PortBessSpec | null
  electricity_price_eur_per_kwh?: number | number[] | null
  export_price_eur_per_kwh?: number | number[] | null
  grid_co2_kg_per_kwh?: number | number[] | null
  allow_grid_export?: boolean
  export_limit_kw?: number | null
  demand_charge_eur_per_kw?: number
  diesel_price_eur_per_l?: number
  carbon_price_eur_per_tonne?: number
  fueleu_penalty_eur_per_kwh?: number
  fueleu_min_gross_tonnage?: number
  fueleu_min_stay_hours?: number
  round_up_non_compliant_hours?: boolean
  include_timeseries?: boolean
}

export interface PortEnergySummary {
  total_vessel_demand_kwh: number
  ops_delivered_kwh: number
  ops_grid_draw_kwh: number
  ops_conversion_losses_kwh: number
  ops_standby_losses_kwh: number
  aux_diesel_kwh: number
  ops_coverage_ratio: number
  pv_generation_kwh: number
  pv_curtailed_kwh: number
  grid_import_kwh: number
  grid_export_kwh: number
  bess_charge_kwh: number
  bess_discharge_kwh: number
  peak_grid_import_kw: number
  peak_unshaved_ops_grid_demand_kw: number
  peak_demand_reduction_kw: number
  max_power_balance_residual_kw: number
  bess_energy_conservation_residual_kwh: number
}

export interface PortFuelEuSummary {
  total_calls: number
  in_scope_calls: number
  exempt_calls: number
  in_scope_berth_hours: number
  in_scope_compliant_hours: number
  in_scope_allowed_transition_hours: number
  in_scope_non_compliant_hours: number
  in_scope_ops_coverage_ratio: number
  ops_scenario_penalty_eur: number
  baseline_penalty_eur: number
  avoided_penalty_eur: number
  fueleu_penalty_eur_per_kwh: number
}

export interface PortEmissionsSummary {
  baseline_co2_kg: number
  ops_diesel_co2_kg: number
  ops_grid_co2_kg: number
  ops_total_co2_kg: number
  net_co2_avoided_kg: number
  avoided_nox_kg: number
  avoided_sox_kg: number
  avoided_pm25_kg: number
  avoided_diesel_fuel_l: number
}

export interface PortFinancialsSummary {
  baseline_diesel_fuel_cost_eur: number
  baseline_carbon_cost_eur: number
  baseline_fueleu_penalty_eur: number
  baseline_total_cost_eur: number
  ops_electricity_energy_cost_eur: number
  ops_demand_charge_eur: number
  ops_diesel_fuel_cost_eur: number
  ops_carbon_cost_eur: number
  ops_fueleu_penalty_eur: number
  ops_total_cost_eur: number
  total_cost_savings_eur: number
  annualized_savings_eur: number
  peak_demand_charge_savings_vs_unshaved_eur: number
}

export interface PortCallResult {
  call_id: string
  berth_id: string
  vessel_type: string
  gross_tonnage: number
  berth_duration_hours: number
  ops_type: string
  sfc_engaged: boolean
  ops_delivered_kwh: number
  aux_diesel_kwh: number
  ops_coverage_ratio: number
  fueleu_in_scope: boolean
  fueleu_compliant_hours: number
  fueleu_non_compliant_hours: number
  fueleu_penalty_eur: number
  baseline_fueleu_penalty_eur: number
}

export interface PortTimeseries {
  ops_delivered_kw: number[]
  ops_grid_draw_kw: number[]
  aux_diesel_kw: number[]
  pv_kw: number[]
  pv_curtailed_kw: number[]
  bess_charge_kw: number[]
  bess_discharge_kw: number[]
  bess_soc: number[]
  grid_import_kw: number[]
  grid_export_kw: number[]
  active_berths: number[]
}

export interface PortColdIroningResponse {
  hydrated_from_environment: TransportHubsHydratedEnvironment | null
  horizon_steps: number
  step_hours: number
  horizon_hours: number
  substation_limit_kw: number
  effective_peak_shave_target_kw: number | null
  energy_summary: PortEnergySummary
  fueleu_maritime: PortFuelEuSummary
  emissions: PortEmissionsSummary
  financials: PortFinancialsSummary
  berth_summaries: Array<Record<string, unknown>>
  call_results: PortCallResult[]
  timeseries: PortTimeseries | null
}

// ---------------------------------------------------------------------------
// 2. Airport eGSE & Electric Aircraft Turnaround Microgrid
// ---------------------------------------------------------------------------

export interface AirportTurnaroundSpec {
  flight_id: string
  aircraft_class: 'narrow_body' | 'wide_body' | 'regional_turboprop' | 'regional_electric'
  t_arr: number
  t_dep: number
  gpu_kw?: number | null
  pca_enabled?: boolean
  pca_cool_setpoint_c?: number | null
  pca_heat_setpoint_c?: number | null
  energy_kwh?: number
  p_max_kw?: number
  charge_efficiency?: number
}

export interface AirportEgseSessionSpec {
  session_id: string
  equipment_type:
    | 'baggage_tractor'
    | 'pushback_tug'
    | 'belt_loader'
    | 'catering_truck'
    | 'fuel_hydrant_truck'
    | 'passenger_stair'
  t_arr: number
  t_dep: number
  battery_capacity_kwh: number
  soc_min?: number
  soc_max?: number
  soc_init: number
  soc_target: number
  v2g_enabled?: boolean
  p_charge_max_kw: number
  p_discharge_max_kw?: number | null
  charge_efficiency?: number
  discharge_efficiency?: number
  degradation_eur_per_kwh?: number
}

export interface AirportBessSpec {
  capacity_kwh: number
  p_charge_max_kw: number
  p_discharge_max_kw: number
  soc_min?: number
  soc_max?: number
  emergency_reserve_soc?: number
  soc_init?: number
  soc_terminal_min?: number | null
  soc_terminal_max?: number | null
  eta_charge?: number
  eta_discharge?: number
  self_discharge_per_hour?: number
  degradation_eur_per_kwh?: number
}

export interface AirportEgseRequest {
  environment_id?: number | null
  import_prices_eur_per_kwh: number[]
  export_prices_eur_per_kwh?: number[] | null
  export_price_ratio?: number | null
  dt_hours?: number | number[]
  ambient_temp_c?: number | number[]
  pv_generation_kw?: number | number[] | null
  terminal_base_load_kw?: number | number[]
  grid_co2_kg_per_kwh?: number | number[] | null
  turnarounds?: AirportTurnaroundSpec[]
  egse_sessions?: AirportEgseSessionSpec[]
  aircraft_charging_sessions?: Array<{
    session_id: string
    t_arr: number
    t_dep: number
    energy_kwh: number
    p_max_kw: number
    charge_efficiency?: number
  }>
  bess?: AirportBessSpec | null
  feeder_import_limit_kw?: number | number[] | null
  feeder_export_limit_kw?: number | number[] | null
  peak_demand_charge_eur_per_kw?: number
  existing_peak_kw?: number
  allow_unserved_energy?: boolean
}

export interface AirportEgseKpis {
  total_opex_savings_eur: number
  total_opex_savings_pct: number
  peak_feeder_reduction_kw: number
  peak_feeder_reduction_pct: number
  deferred_substation_upgrade_kw: number
  avoided_apu_jet_fuel_kg: number
  avoided_apu_co2_kg: number
  avoided_diesel_gse_liters: number
  avoided_diesel_gse_co2_kg: number
  avoided_fossil_co2_kg: number
  grid_co2_reduction_kg: number
  net_avoided_co2_kg: number
  unserved_turnaround_energy_kwh: number
  pv_self_consumption_pct: number
  microgrid_self_sufficiency_pct: number
  bess_equivalent_full_cycles: number
  emergency_reserve_kwh: number
}

export interface AirportEgseResponse {
  hydrated_from_environment: TransportHubsHydratedEnvironment | null
  baseline: {
    energy_cost_eur: number
    degradation_cost_eur: number
    peak_demand_cost_eur: number
    total_cost_eur: number
    peak_import_kw: number
    grid_import_kwh: number
    grid_export_kwh: number
    grid_co2_kg: number
    feasible: boolean
  }
  flexible: {
    energy_cost_eur: number
    degradation_cost_eur: number
    peak_demand_cost_eur: number
    total_cost_eur: number
    peak_import_kw: number
    grid_import_kwh: number
    grid_export_kwh: number
    grid_co2_kg: number
    bess_dispatch: {
      bess_charge_kw: number[]
      bess_discharge_kw: number[]
      bess_net_kw: number[]
      soc_trajectory: number[]
      effective_soc_min: number
    }
    charging_sessions: Array<{
      session_id: string
      category: string
      equipment_type: string
      t_arr: number
      t_dep: number
      delivered_kwh?: number
      required_kwh?: number
      unserved_kwh?: number
      v2g_enabled?: boolean
    }>
  }
  kpis: AirportEgseKpis
  apron_loads: {
    gpu_kw: number[]
    pca_kw: number[]
    apron_fixed_kw: number[]
    active_aircraft_count: number[]
    pv_kw: number[]
    terminal_base_kw: number[]
  }
  profiles: {
    baseline_net_load_kw: number[]
    flexible_net_load_kw: number[]
    baseline_grid_import_kw: number[]
    flexible_grid_import_kw: number[]
    baseline_grid_export_kw: number[]
    flexible_grid_export_kw: number[]
    baseline_aircraft_charge_kw: number[]
    flexible_aircraft_charge_kw: number[]
    baseline_egse_kw: number[]
    flexible_egse_kw: number[]
  }
}

// ---------------------------------------------------------------------------
// 3. Rail / Metro Regenerative Braking Wayside ESS (EN 50163)
// ---------------------------------------------------------------------------

export interface RailRegenEssRequest {
  environment_id?: number | null
  traction_demand_kw: number[]
  regen_braking_kw: number[]
  import_price_eur_per_kwh: number | number[]
  export_price_eur_per_kwh?: number | number[]
  pv_kw?: number | number[] | null
  receptivity_fraction?: number | number[]
  step_hours?: number
  nominal_voltage_v?: number
  eta_rectifier?: number
  reversible_substation?: boolean
  eta_inverter?: number
  substation_import_limit_kw?: number | null
  grid_export_limit_kw?: number | null
  capacity_kwh: number
  p_charge_max_kw: number
  p_discharge_max_kw: number
  eta_charge?: number
  eta_discharge?: number
  soc_min?: number
  soc_max?: number
  soc_init?: number
  standby_loss_kw?: number
  enforce_terminal_soc?: boolean
  demand_charge_eur_per_kw?: number
  billing_period_steps?: number | null
  emission_factor_kg_per_kwh?: number | number[] | null
}

export interface RailRegenEssResponse {
  hydrated_from_environment: TransportHubsHydratedEnvironment | null
  horizon_steps: number
  step_hours: number
  nominal_voltage_v: number
  reversible_substation: boolean
  enforce_terminal_soc: boolean
  timeseries: {
    traction_demand_kw: number[]
    regen_braking_kw: number[]
    regen_train_to_train_kw: number[]
    net_dc_load_kw: number[]
    surplus_regen_kw: number[]
    regen_to_ess_kw: number[]
    regen_to_grid_kw: number[]
    regen_rheostatic_waste_kw: number[]
    ess_charge_from_grid_kw: number[]
    ess_charge_total_kw: number[]
    ess_discharge_kw: number[]
    ess_soc: number[]
    pv_kw: number[]
    grid_import_kw: number[]
    grid_export_kw: number[]
  }
  baseline_no_ess: {
    energy_cost_eur: number
    demand_charge_cost_eur: number
    total_cost_eur: number
    peak_grid_import_kw: number
    grid_import_kwh: number
    regen_rheostatic_waste_kwh: number
    braking_recovery_ratio_pct: number
    co2_emissions_kg: number
  }
  kpis: {
    total_traction_demand_kwh: number
    total_regen_braking_kwh: number
    regen_train_to_train_kwh: number
    regen_to_ess_kwh: number
    regen_to_grid_kwh: number
    regen_rheostatic_waste_kwh: number
    braking_recovery_ratio_pct: number
    baseline_braking_recovery_ratio_pct: number
    rheostatic_waste_avoided_kwh: number
    rheostatic_waste_avoided_mwh: number
    grid_import_kwh: number
    peak_grid_import_kw: number
    baseline_peak_grid_import_kw: number
    substation_peak_shaved_kw: number
    energy_cost_eur: number
    demand_charge_cost_eur: number
    total_cost_eur: number
    baseline_total_cost_eur: number
    energy_cost_savings_eur: number
    demand_charge_savings_eur: number
    total_cost_savings_eur: number
    co2_emissions_kg: number
    baseline_co2_emissions_kg: number
    co2_avoided_kg: number
    ess_equivalent_full_cycles: number
  }
  conservation: {
    max_braking_balance_error_kw: number
    max_dc_bus_balance_error_kw: number
    max_ac_bus_balance_error_kw: number
    ess_soc_balance_error_kwh: number
    max_charge_discharge_overlap_kw: number
    max_grid_import_export_overlap_kw: number
    max_soc_bound_violation: number
  }
}

export function runPortColdIroning(
  token: string,
  payload: PortColdIroningRequest,
  signal?: AbortSignal,
): Promise<PortColdIroningResponse> {
  return apiFetch<PortColdIroningResponse>('/transport-hubs/port-cold-ironing', {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
    signal,
  })
}

export function runAirportEgse(
  token: string,
  payload: AirportEgseRequest,
  signal?: AbortSignal,
): Promise<AirportEgseResponse> {
  return apiFetch<AirportEgseResponse>('/transport-hubs/airport-egse', {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
    signal,
  })
}

export function runRailRegenEss(
  token: string,
  payload: RailRegenEssRequest,
  signal?: AbortSignal,
): Promise<RailRegenEssResponse> {
  return apiFetch<RailRegenEssResponse>('/transport-hubs/rail-regen-ess', {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
    signal,
  })
}
