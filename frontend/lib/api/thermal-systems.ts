import { apiFetch } from '@/lib/api/core'

export interface HydratedEnvironmentInfo {
  environment_id: number
  environment_name: string
  country: string
  asset_capacities_kw: Record<string, number>
  applied_defaults: Record<string, unknown>
}

// ---------------------------------------------------------------------------
// 1. EU EED CHP Cogeneration
// ---------------------------------------------------------------------------

export interface ChpSystemRequest {
  environment_id?: number | null
  heat_demand_kw: number[]
  elec_demand_kw: number[]
  elec_price_eur_per_kwh: number | number[]
  elec_export_price_eur_per_kwh?: number | number[] | null
  fuel_price_eur_per_kwh?: number | number[]
  carbon_price_eur_per_ton?: number
  dt_hours?: number
  chp_type?: 'back_pressure' | 'extraction_condensing'
  dispatch_mode?: 'spark_spread' | 'heat_led' | 'power_led'
  p_rated_kw?: number | null
  eta_e_rated?: number
  eta_th_rated?: number
  min_load_fraction?: number
  eta_boiler?: number
  grid_ef_kg_per_kwh?: number | null
  fuel_ef_kg_per_kwh?: number | null
  allow_heat_dump?: boolean
  allow_grid_export?: boolean
  compare_modes?: boolean
  include_timeseries?: boolean
}

export interface ChpModeComparisonEntry {
  total_system_cost_eur: number
  cost_savings_eur: number
  cost_savings_pct: number
  co2_reduction_kg: number
  annual_pes_pct: number
  high_efficiency_chp: boolean
  hours_on: number
  n_starts: number
  energy_reconciled: boolean
  cost_reconciled: boolean
}

export interface ChpDispatchTimeseries {
  chp_elec_kw: number[]
  chp_heat_useful_kw: number[]
  chp_heat_dump_kw: number[]
  chp_heat_loss_kw: number[]
  chp_fuel_kw: number[]
  boiler_heat_kw: number[]
  grid_import_kw: number[]
  grid_export_kw: number[]
  is_on: boolean[]
  clean_spark_spread_eur_per_kwh: number[]
  step_cost_eur: number[]
  baseline_step_cost_eur: number[]
}

export interface ChpSystemResponse {
  chp_type: string
  dispatch_mode: string
  rated_operating_point: Record<string, number | string | boolean>
  rated_eed: Record<string, number | string | boolean>
  dispatch: {
    hours_on: number
    n_starts: number
    capacity_factor: number
    total_chp_elec_kwh: number
    total_chp_heat_useful_kwh: number
    total_boiler_heat_kwh: number
    total_grid_import_kwh: number
    total_grid_export_kwh: number
    timeseries?: ChpDispatchTimeseries
    [key: string]: unknown
  }
  dispatched_eed: Record<string, number | string | boolean>
  annual_pes_pct: number
  high_efficiency_chp: boolean
  total_system_cost_eur: number
  baseline_total_cost_eur: number
  cost_savings_eur: number
  cost_savings_pct: number
  co2_reduction_kg: number
  co2_reduction_pct: number
  energy_reconciled: boolean
  cost_reconciled: boolean
  mode_comparison: Record<string, ChpModeComparisonEntry> | null
  hydrated_from_environment: HydratedEnvironmentInfo | null
}

// ---------------------------------------------------------------------------
// 2. EN 14825 / NEN 7120 Bivalent Hybrid Heat Pump
// ---------------------------------------------------------------------------

export interface BivalentHybridHpRequest {
  environment_id?: number | null
  outdoor_temp_c: number[]
  heat_demand_kw: number[]
  hp_rated_thermal_kw?: number | null
  boiler_rated_thermal_kw?: number | null
  elec_import_price_eur_per_kwh: number | number[]
  gas_price_eur_per_kwh: number | number[]
  step_hours?: number
  elec_export_price_eur_per_kwh?: number | number[]
  pv_kw?: number | number[]
  carbon_price_eur_per_ton?: number
  elec_emission_factor_kg_per_kwh?: number | null
  gas_emission_factor_kg_per_kwh?: number | null
  demand_charge_eur_per_kw?: number
  t_bivalent_c?: number | null
  include_timeseries?: boolean
}

export interface HybridStrategyKpis {
  scop: number | null
  system_thermal_efficiency: number | null
  electrification_share_beta: number
  total_heat_demand_kwh: number
  total_delivered_thermal_kwh: number
  total_hp_thermal_kwh: number
  total_boiler_thermal_kwh: number
  total_unmet_thermal_kwh: number
  total_hp_elec_kwh: number
  total_grid_import_kwh: number
  total_gas_fuel_kwh: number
  peak_grid_import_kw: number
  co2_total_kg: number
  total_cost_eur: number
  hp_operating_hours: number
  boiler_operating_hours: number
}

export interface HybridStrategyConservation {
  thermal_balance_ok: boolean
  electrical_balance_ok: boolean
  co2_balance_ok: boolean
}

export interface HybridStrategyResult {
  kpis: HybridStrategyKpis
  conservation: HybridStrategyConservation
  timeseries?: {
    q_hp_th_kw: number[]
    q_boiler_th_kw: number[]
    q_unmet_kw: number[]
    hp_elec_kw: number[]
    grid_import_kw: number[]
    grid_export_kw: number[]
  }
}

export interface HybridPairComparison {
  cost_savings_eur: number
  cost_savings_pct: number
  gas_savings_kwh: number
  gas_savings_pct: number
  co2_reduction_kg: number
  co2_reduction_pct: number
  peak_grid_import_delta_kw: number
}

export interface BivalentHybridHpResponse {
  metadata: {
    n_steps: number
    step_hours: number
    horizon_hours: number
    t_bivalent_used_c: number
    [key: string]: unknown
  }
  analytical: {
    t_biv_thermal_c: number
    mean_cop_econ: number | null
    mean_cop_co2: number | null
    hours_hp_economically_favorable_grid: number
    timeseries?: {
      t_supply_c: number[]
      q_hp_max_kw: number[]
      hp_cop: number[]
    }
    [key: string]: unknown
  }
  strategies: Record<
    'boiler_only' | 'bivalent_alternative' | 'bivalent_parallel' | 'price_optimal_hybrid',
    HybridStrategyResult
  >
  comparison: {
    best_cost_strategy: string
    all_strategies_identical_thermal_delivery: boolean
    price_optimal_dominates_all: boolean
    price_optimal_vs_boiler_only: HybridPairComparison
    price_optimal_vs_bivalent_parallel: HybridPairComparison
    price_optimal_vs_bivalent_alternative: HybridPairComparison
    bivalent_parallel_vs_boiler_only: HybridPairComparison
    bivalent_alternative_vs_boiler_only: HybridPairComparison
  }
  hydrated_from_environment: HydratedEnvironmentInfo | null
}

// ---------------------------------------------------------------------------
// 3. Multi-Node Stratified TES Tank & Legionella Pasteurization
// ---------------------------------------------------------------------------

export interface StratifiedTesRequest {
  environment_id?: number | null
  q_discharge_kw: number[]
  num_nodes?: number
  volume_l?: number
  height_to_diameter_ratio?: number
  u_loss_w_m2_k?: number
  dt_hours?: number
  t_source_c?: number | number[]
  eta_lorentz?: number
  p_hp_elec_max_kw?: number | null
  t_charge_target_c?: number
  t_charge_trigger_c?: number
  p_aux_max_kw?: number
  pasteurization_enabled?: boolean
  pasteurization_interval_hours?: number
  pasteurization_temp_c?: number
  pasteurization_hold_hours?: number
  pasteurization_scope?: 'all' | 'top'
}

export interface TesSimulationBlock {
  num_nodes: number
  scop: number
  system_spf: number
  total_hp_heat_kwh: number
  total_hp_elec_kwh: number
  total_aux_heat_kwh: number
  total_aux_elec_kwh: number
  total_elec_kwh: number
  total_discharged_kwh: number
  total_ambient_loss_kwh: number
  final_node_temps_c: number[]
  top_temp_c_series: number[]
  bottom_temp_c_series: number[]
  cop_series: number[]
  mean_stratification_delta_t_c: number
  mean_mix_number: number
  energy_reconciled: boolean
}

export interface StratifiedTesResponse {
  num_nodes: number
  num_steps: number
  dt_hours: number
  stratified: TesSimulationBlock
  mixed_baseline: TesSimulationBlock
  stratified_scop: number
  mixed_scop: number
  stratified_system_spf: number
  mixed_system_spf: number
  cop_uplift_pct: number
  stratified_total_elec_kwh: number
  mixed_total_elec_kwh: number
  electricity_savings_kwh: number
  electricity_savings_pct: number
  exergy_retained_ratio: number
  pasteurization_enabled: boolean
  pasteurization_cycles_scheduled: number
  pasteurization_cycles_completed: number
  pasteurization_compliance_rate: number
  pasteurization_compliant: boolean
  pasteurization_elec_overhead_kwh: number
  energy_reconciled: boolean
  hydrated_from_environment: HydratedEnvironmentInfo | null
}

// ---------------------------------------------------------------------------
// 4. ATES / Dutch WKO Seasonal Aquifer Storage (BRL 6000-21)
// ---------------------------------------------------------------------------

export interface AtesSeasonalRequest {
  environment_id?: number | null
  heating_demand_kw: number[]
  cooling_demand_kw: number[]
  ambient_temp_c: number[]
  step_hours?: number
  pv_kw?: number | number[]
  electricity_import_price_eur_per_kwh?: number | number[]
  electricity_export_price_eur_per_kwh?: number | number[]
  grid_emission_factor_kg_per_kwh?: number | number[] | null
  t_warm_c?: number
  t_cold_c?: number
  hp_max_th_kw?: number | null
  t_heating_supply_c?: number
  free_cooling_max_th_kw?: number
  max_well_flow_m3_per_h?: number | null
  max_imbalance_ratio?: number
  regeneration_enabled?: boolean
  regen_max_th_kw?: number | null
  include_timeseries?: boolean
}

export interface AtesAquiferSnapshot {
  q_ext_warm_kwh_th: number
  q_inj_warm_kwh_th: number
  net_imbalance_kwh_th: number
  total_turnover_kwh_th: number
  imbalance_ratio: number
  max_imbalance_ratio: number
  is_compliant: boolean
  total_well_volume_m3: number
}

export interface AtesSeasonalResponse {
  config: {
    n_steps: number
    step_hours: number
    t_warm_c: number
    t_cold_c: number
    hp_cop_heating: number
    max_imbalance_ratio: number
    regeneration_enabled: boolean
    [key: string]: unknown
  }
  energy_summary: Record<string, number>
  aquifer_balance: {
    before_regeneration: AtesAquiferSnapshot
    after_regeneration: AtesAquiferSnapshot
    regeneration: {
      enabled: boolean
      mode: string
      required_kwh_th: number
      delivered_kwh_th: number
      warm_recharge_kwh_th: number
      cold_recharge_kwh_th: number
      unmet_kwh_th: number
      regen_elec_kwh: number
      eligible_steps: number
      active_steps: number
      restored_compliance: boolean
    }
  }
  kpis: {
    ates_total_elec_kwh: number
    baseline_total_elec_kwh: number
    electricity_savings_kwh: number
    cost_savings_eur: number
    peak_elec_reduction_kw: number
    co2_savings_kg: number
    ates_spf_system: number
    baseline_spf_system: number
    compliant_before_regen: boolean
    compliant_after_regen: boolean
    [key: string]: number | boolean
  }
  baseline_summary: Record<string, number>
  conservation: {
    all_conserved: boolean
    [key: string]: number | boolean
  }
  timeseries: {
    hp_th_kw: number[]
    ates_cool_th_kw: number[]
    q_ext_warm_kw: number[]
    q_inj_warm_kw: number[]
    regen_heat_th_kw: number[]
    regen_cold_th_kw: number[]
    total_elec_load_kw: number[]
    baseline_total_elec_load_kw: number[]
    [key: string]: number[]
  } | null
  hydrated_from_environment: HydratedEnvironmentInfo | null
}

// ---------------------------------------------------------------------------
// API Client Functions
// ---------------------------------------------------------------------------

export function evaluateChpSystem(
  token: string,
  payload: ChpSystemRequest,
): Promise<ChpSystemResponse> {
  return apiFetch<ChpSystemResponse>('/thermal-systems/chp-system', {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
  })
}

export function evaluateBivalentHybridHp(
  token: string,
  payload: BivalentHybridHpRequest,
): Promise<BivalentHybridHpResponse> {
  return apiFetch<BivalentHybridHpResponse>('/thermal-systems/bivalent-hybrid-hp', {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
  })
}

export function evaluateStratifiedTes(
  token: string,
  payload: StratifiedTesRequest,
): Promise<StratifiedTesResponse> {
  return apiFetch<StratifiedTesResponse>('/thermal-systems/stratified-tes', {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
  })
}

export function evaluateAtesSeasonal(
  token: string,
  payload: AtesSeasonalRequest,
): Promise<AtesSeasonalResponse> {
  return apiFetch<AtesSeasonalResponse>('/thermal-systems/ates-seasonal', {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
  })
}
