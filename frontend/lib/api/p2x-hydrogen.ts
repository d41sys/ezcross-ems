import { apiFetch } from '@/lib/api/core'

export interface HydratedEnvironmentInfo {
  environment_id: number
  environment_name: string
  country: string
  solar_pv_capacity_kw: number
  applied_defaults: string[]
}

// ─── 1. RFNBO Green Hydrogen Value Chain ────────────────────────────────────

export type ElectrolyserTechnology = 'PEM' | 'ALKALINE' | 'SOEC'
export type RfnboTemporalCorrelation = 'hourly' | 'monthly'

export interface HydrogenValueChainRequest {
  environment_id?: number | null
  available_power_kw: number[]
  rated_capacity_kw?: number
  technology?: ElectrolyserTechnology
  timestep_hours?: number
  waste_heat_recovery_fraction?: number
  h2_demand_kg?: number[] | null
  storage_capacity_kg?: number
  initial_storage_kg?: number
  storage_pressure_bar?: number
  temporal_correlation?: RfnboTemporalCorrelation
  additionality_met?: boolean
  geographical_correlation_met?: boolean
  grid_ef_kg_co2e_per_kwh?: number | null
  renewable_avail_kwh?: number[] | null
  electricity_price_eur_per_kwh?: number
  baseline_grid_price_eur_per_kwh?: number | null
  project_lifetime_years?: number
  discount_rate?: number
  heat_credit_eur_per_kwh?: number
  o2_credit_eur_per_kg?: number
  annualize?: boolean
}

export interface HydrogenValueChainBaselineDelta {
  baseline_label: string
  baseline_electricity_price_eur_per_kwh: number
  baseline_net_lcoh_eur_per_kg: number
  baseline_ghg_intensity_kg_co2e_per_kg_h2: number
  baseline_rfnbo_share: number
  baseline_rfnbo_compliant: boolean
  lcoh_delta_eur_per_kg: number
  ghg_intensity_delta_kg_co2e_per_kg_h2: number
  rfnbo_share_delta: number
}

export interface HydrogenValueChainElectrolyserResult {
  technology: ElectrolyserTechnology
  rated_capacity_kw: number
  timestep_hours: number
  steps: number
  h2_produced_kg: number
  input_elec_kwh: number
  total_elec_consumed_kwh: number
  curtailed_elec_kwh: number
  waste_heat_recovered_kwh: number
  water_consumed_l: number
  o2_byproduct_kg: number
  capacity_factor: number
  mean_lhv_efficiency: number
  mean_sec_kwh_per_kg: number
  energy_reconciled: boolean
  h2_produced_kg_series: number[]
  input_elec_kwh_series: number[]
  curtailed_elec_kwh_series: number[]
}

export interface HydrogenValueChainStorageResult {
  storage_capacity_kg: number
  storage_pressure_bar: number
  initial_soc_kg: number
  final_soc_kg: number
  delivered_kg: number
  compression_elec_kwh: number
  round_trip_efficiency: number
  mass_reconciled: boolean
  soc_kg_series: number[]
  delivered_kg_series: number[]
}

export interface HydrogenValueChainRfnboResult {
  temporal_correlation: RfnboTemporalCorrelation
  additionality_met: boolean
  geographical_correlation_met: boolean
  renewable_elec_share: number
  rfnbo_h2_kg: number
  non_rfnbo_h2_kg: number
  rfnbo_share: number
  ghg_intensity_kg_co2e_per_kg_h2: number
  ghg_threshold_kg_co2e_per_kg_h2: number
  ghg_savings_pct: number
  ghg_threshold_met: boolean
  rfnbo_compliant: boolean
  rfnbo_reconciled: boolean
}

export interface HydrogenValueChainLcohResult {
  capex_eur_per_kg: number
  stack_replacement_eur_per_kg: number
  fixed_opex_eur_per_kg: number
  electricity_eur_per_kg: number
  compression_and_water_eur_per_kg: number
  byproduct_credit_eur_per_kg: number
  gross_lcoh_eur_per_kg: number
  net_lcoh_eur_per_kg: number
  lcoh_reconciled: boolean
}

export interface HydrogenValueChainSummary {
  technology: ElectrolyserTechnology
  h2_produced_kg: number
  h2_delivered_kg: number
  rfnbo_compliant: boolean
  rfnbo_share: number
  ghg_intensity_kg_co2e_per_kg_h2: number
  net_lcoh_eur_per_kg: number
  round_trip_efficiency: number
  all_reconciled: boolean
}

export interface HydrogenValueChainResponse {
  electrolyser: HydrogenValueChainElectrolyserResult
  storage: HydrogenValueChainStorageResult
  rfnbo: HydrogenValueChainRfnboResult
  lcoh: HydrogenValueChainLcohResult
  annualization_factor: number
  all_reconciled: boolean
  summary: HydrogenValueChainSummary
  baseline_delta: HydrogenValueChainBaselineDelta
  hydrated_from_environment: HydratedEnvironmentInfo | null
}

// ─── 2. ISO 6976 Power-to-Gas Blending & Linepack ───────────────────────────

export type GasGridSpec = 'H_gas' | 'L_gas' | 'custom'

export interface PowerToGasBlendingRequest {
  environment_id?: number | null
  elec_price_eur_per_kwh: number[]
  gas_demand_kw_th: number[]
  gas_price_eur_per_kwh_th?: number | number[]
  curtailed_res_kw?: number[] | null
  dt_hours?: number
  grid_spec?: GasGridSpec | null
  base_composition?: Record<string, number> | null
  h2_max_vol_fraction?: number
  p_elec_max_kw?: number
  eta_elec_lhv?: number
  p_sabatier_h2_max_kw?: number
  eta_heat_recovery?: number
  co2_price_eur_per_t?: number
  heat_credit_eur_per_kwh_th?: number
  pipe_geometric_volume_m3?: number
  enforce_terminal_linepack?: boolean
}

export interface PowerToGasBlendingMetadata {
  n_steps: number
  dt_hours: number
  grid_spec: GasGridSpec
  reference_condition: string
  wobbe_min_mj_nm3: number
  wobbe_max_mj_nm3: number
  h2_max_vol_fraction: number
  max_h2_injection_fraction: number
  max_h2_energy_fraction_lhv: number
  binding_blend_constraint: string
  linepack_usable_kwh: number
}

export interface PowerToGasBlendingKpis {
  baseline_gas_only_cost_eur: number
  total_net_cost_eur: number
  net_savings_eur: number
  savings_pct: number
  total_gas_demand_kwh_th: number
  total_natgas_import_kwh_th: number
  total_h2_direct_kwh_lhv: number
  total_sng_kwh_lhv: number
  total_p2g_gas_kwh_th: number
  total_curtailed_res_used_kwh: number
  total_waste_heat_recovered_kwh: number
  total_h2_produced_kg: number
  total_co2_consumed_kg: number
  min_wobbe_superior_mj_nm3: number
  max_wobbe_superior_mj_nm3: number
  max_h2_vol_fraction_observed: number
  wobbe_compliant_all_steps: boolean
  h2_vol_compliant_all_steps: boolean
  pressure_compliant_all_steps: boolean
  all_constraints_compliant: boolean
}

export interface PowerToGasBlendingTimeseries {
  gas_demand_kwh_th: number[]
  natgas_import_kwh_th: number[]
  h2_direct_kwh_lhv: number[]
  sng_produced_kwh_lhv: number[]
  electrolyser_power_kw: number[]
  curtailed_res_used_kw: number[]
  linepack_inventory_kwh: number[]
  linepack_pressure_bar: number[]
  wobbe_superior_mj_nm3: number[]
  h2_vol_fraction: number[]
  step_net_cost_eur: number[]
}

export interface PowerToGasBlendingResponse {
  metadata: PowerToGasBlendingMetadata
  kpis: PowerToGasBlendingKpis
  timeseries: PowerToGasBlendingTimeseries
  hydrated_from_environment: HydratedEnvironmentInfo | null
}

// ─── 3. SAE J2601 Hydrogen Refueling Station ────────────────────────────────

export interface HydrogenRefuelingStationRequest {
  environment_id?: number | null
  h35_demand_kg: number[]
  h70_demand_kg: number[]
  electricity_price_eur_per_kwh: number[]
  pv_generation_kw?: number[] | null
  dt_hours?: number
  ambient_temp_c?: number
  electrolyser_max_power_kw?: number
  grid_import_cap_kw?: number | null
  grid_emission_factor_kg_co2e_per_kwh?: number | null
  storage_terminal_min_kg?: number | null
  total_capex_eur?: number
  discount_rate?: number
  lifetime_years?: number
  h70_dispenser_capacity_kg_per_h?: number
  h35_dispenser_capacity_kg_per_h?: number
}

export interface HydrogenRefuelingStationDispatch {
  total_cost_eur: number
  h2_produced_kg: number[]
  storage_soc_kg: number[]
  pv_used_kwh: number[]
  grid_import_kwh: number[]
  summary: {
    total_demand_kg: number
    total_h2_produced_kg: number
    total_unserved_h2_kg: number
    total_pv_used_kwh: number
    total_grid_import_kwh: number
    initial_storage_kg: number
    final_storage_kg: number
  }
}

export interface HydrogenRefuelingStationCascade {
  dispensed_h35_kg: number[]
  dispensed_h70_kg: number[]
  precooling_kwh: number[]
  summary: {
    total_demand_kg: number
    total_dispensed_kg: number
    total_dispensed_h35_kg: number
    total_dispensed_h70_kg: number
    fulfillment_rate: number
    hp_readiness_fraction: number
    total_compression_kwh: number
    total_precooling_kwh: number
  }
}

export interface HydrogenRefuelingStationEconomics {
  total_cost_eur: number
  lcoh_total_eur_per_kg: number
  total_co2e_kg: number
  carbon_intensity_kg_co2e_per_kg_h2: number
  rfnbo_compliant: boolean
  rfnbo_ghg_savings_pct: number
}

export interface HydrogenRefuelingStationBaselineDelta {
  cost_savings_eur: number
  cost_savings_pct: number
  lcoh_reduction_eur_per_kg: number
  co2e_reduction_kg: number
  grid_import_reduction_kwh: number
  pv_self_consumption_rate: number
}

export interface HydrogenRefuelingStationCompliance {
  afir_art6_min_daily_capacity_kg: number
  afir_rated_h70_capacity_kg_per_day: number
  afir_capacity_adequacy_ratio: number
  afir_compliant: boolean
  observed_avg_daily_dispensed_kg: number
  observed_avg_daily_h70_kg: number
  rfnbo_threshold_kg_co2e_per_kg_h2: number
  rfnbo_carbon_intensity_kg_co2e_per_kg_h2: number
  rfnbo_compliant: boolean
  rfnbo_ghg_savings_pct: number
}

export interface HydrogenRefuelingStationResponse {
  thermodynamics: {
    tank_temp_k: number
    mean_ambient_temp_c: number
    z_at_700_bar_tank_temp: number
    weighted_average_compression_sec_kwh_per_kg: number
  }
  dispatch: HydrogenRefuelingStationDispatch
  cascade: HydrogenRefuelingStationCascade
  economics: HydrogenRefuelingStationEconomics
  baseline_grid_only: {
    economics: HydrogenRefuelingStationEconomics
    final_storage_kg: number
  }
  baseline_delta: HydrogenRefuelingStationBaselineDelta
  compliance: HydrogenRefuelingStationCompliance
  hydrated_from_environment: HydratedEnvironmentInfo | null
}

// ─── API Client Functions ───────────────────────────────────────────────────

export function evaluateHydrogenValueChain(
  token: string,
  payload: HydrogenValueChainRequest,
): Promise<HydrogenValueChainResponse> {
  return apiFetch<HydrogenValueChainResponse>('/p2x-hydrogen/value-chain', {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
  })
}

export function evaluatePowerToGasBlending(
  token: string,
  payload: PowerToGasBlendingRequest,
): Promise<PowerToGasBlendingResponse> {
  return apiFetch<PowerToGasBlendingResponse>('/p2x-hydrogen/gas-blending', {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
  })
}

export function evaluateHydrogenRefuelingStation(
  token: string,
  payload: HydrogenRefuelingStationRequest,
): Promise<HydrogenRefuelingStationResponse> {
  return apiFetch<HydrogenRefuelingStationResponse>('/p2x-hydrogen/refueling-station', {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
  })
}
