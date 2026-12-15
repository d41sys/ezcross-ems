import { apiFetch } from '@/lib/api/core'

export interface HydratedEnvironmentInfo {
  environment_id: number
  environment_name: string
  country: string
  latitude: number | null
  longitude: number | null
  asset_count: number
  lec_count: number
  unit_convention: string
  applied_overrides: Record<string, number | string>
  notes: string[]
}

// ─── 1. EU ETS / CBAM Fuel Switching ─────────────────────────────────────────

export interface GasBoilerInput {
  max_th_kw: number
  eta_gas?: number
  gas_co2_kg_per_kwh_fuel?: number
  om_eur_per_kwh_th?: number
}

export interface ElectricBoilerInput {
  max_th_kw?: number
  eta_elec_boiler?: number
  om_eur_per_kwh_th?: number
}

export interface HthpInput {
  max_th_kw?: number
  cop_hthp?: number | number[]
  om_eur_per_kwh_th?: number
}

export interface CleanFuelBurnerInput {
  max_th_kw?: number
  eta_clean_fuel?: number
  clean_fuel_co2_kg_per_kwh_fuel?: number
  clean_fuel_eur_per_kwh?: number | number[]
  om_eur_per_kwh_th?: number
  fuel_name?: string
}

export interface IndustrialTesInput {
  capacity_kwh_th?: number
  max_charge_kw_th?: number
  max_discharge_kw_th?: number
  eta_charge?: number
  eta_discharge?: number
  standby_loss_per_hour?: number
  soc_min?: number
  soc_max?: number
  soc_init?: number
}

export interface EtsCbamInput {
  year?: number
  production_tonnes?: number
  benchmark_tco2_per_tonne?: number
  include_scope2_in_carbon_price?: boolean
  tradeable_free_allocation?: boolean
}

export interface FuelSwitchingEtsRequest {
  environment_id?: number | null
  dt_hours?: number
  heat_demand_kw_th: number[]
  electricity_price_eur_per_kwh: number | number[]
  gas_price_eur_per_kwh: number | number[]
  eua_price_eur_per_tco2?: number | number[]
  grid_co2_kg_per_kwh?: number | number[] | null
  pv_generation_kw?: number | number[] | null
  pv_export_price_eur_per_kwh?: number | number[]
  grid_import_limit_kw?: number | null
  demand_charge_eur_per_kw?: number
  gas_boiler: GasBoilerInput
  electric_boiler?: ElectricBoilerInput | null
  hthp?: HthpInput | null
  clean_fuel_burner?: CleanFuelBurnerInput | null
  tes?: IndustrialTesInput | null
  ets_cbam?: EtsCbamInput | null
  include_timeseries?: boolean
}

export interface MaccCurveEntry {
  technology: string
  dispatched_heat_kwh_th: number
  incremental_energy_om_cost_eur: number
  abatement_tco2: number
  mac_ex_carbon_eur_per_tco2: number | null
  cumulative_abatement_tco2: number
}

export interface FuelSwitchingEtsResponse {
  hydrated_from_environment: HydratedEnvironmentInfo | null
  metadata: {
    n_steps: number
    dt_hours: number
    horizon_hours: number
    year: number
    cbam_phase_in_factor: number
    free_allocation_factor: number
    include_scope2_in_carbon_price: boolean
    tradeable_free_allocation: boolean
    selected_strategy: string
    effective_carbon_shadow_multiplier: number
    peak_grid_cap_kw: number | null
  }
  baseline: {
    total_cost_eur: number
    energy_om_cost_eur: number
    net_carbon_cost_eur: number
    heat_demand_kwh_th: number
    gas_heat_kwh_th: number
    ets_cbam: {
      scope1_emissions_tco2: number
      scope2_emissions_tco2: number
      total_emissions_tco2: number
      free_allocation_tco2: number
      chargeable_emissions_tco2: number
      net_carbon_cost_eur: number
      specific_embedded_emissions_tco2_per_tonne: number | null
    }
  }
  hybrid: {
    total_cost_eur: number
    energy_om_cost_eur: number
    net_carbon_cost_eur: number
    gas_heat_kwh_th: number
    electric_boiler_heat_kwh_th: number
    hthp_heat_kwh_th: number
    clean_fuel_heat_kwh_th: number
    electrification_share: number
    clean_fuel_share: number
    gas_share: number
    peak_grid_import_kw: number
    tes_charge_kwh_th: number
    tes_discharge_kwh_th: number
    ets_cbam: {
      scope1_emissions_tco2: number
      scope2_emissions_tco2: number
      total_emissions_tco2: number
      free_allocation_tco2: number
      chargeable_emissions_tco2: number
      net_carbon_cost_eur: number
      specific_embedded_emissions_tco2_per_tonne: number | null
    }
  }
  comparison: {
    total_cost_savings_eur: number
    total_cost_savings_pct: number | null
    energy_om_cost_delta_eur: number
    carbon_cost_savings_eur: number
    avoided_scope1_tco2: number
    avoided_scope2_tco2: number
    avoided_scope12_tco2: number
    avoided_covered_tco2: number
    avoided_chargeable_tco2: number
    mac_ex_carbon_eur_per_tco2: number | null
    dominance_satisfied: boolean
    macc_curve: MaccCurveEntry[]
  }
  carbon_switching_prices: Record<string, Record<string, Record<string, number | null>>>
  conservation: {
    max_thermal_balance_error_kw_th: number
    max_electrical_balance_error_kw: number
    max_tes_step_error_kwh_th: number
    tes_energy_balance_error_kwh_th: number
    fuel_emissions_balance_error_tco2: number
    all_balanced: boolean
  }
  timeseries: {
    gas_heat_kw_th: number[]
    electric_boiler_heat_kw_th: number[]
    hthp_heat_kw_th: number[]
    clean_fuel_heat_kw_th: number[]
    tes_charge_kw_th: number[]
    tes_discharge_kw_th: number[]
    tes_energy_kwh_th: number[]
    tes_soc: number[]
    grid_import_kw: number[]
    csp_electric_boiler_eur_per_tco2: (number | null)[]
    csp_hthp_eur_per_tco2: (number | null)[]
    csp_clean_fuel_eur_per_tco2: (number | null)[]
  } | null
}

// ─── 2. Steam & Compressed Air Flexibility ───────────────────────────────────

export interface CompressedAirInput {
  demand_nm3_per_min: number[]
  electricity_prices_eur_per_mwh?: number[] | null
  tank_volume_m3: number
  p_min_bar_g: number
  p_max_bar_g: number
  t_tank_k?: number
  p_atm_bar?: number
  p_init_bar_g?: number | null
  p_base_bar_g?: number | null
  p_ref_bar_g?: number | null
  compressor_type?: 'vsd' | 'load_unload'
  rated_power_kw: number
  rated_flow_nm3_per_min: number
  no_load_power_fraction?: number | null
  min_flow_nm3_per_min?: number
  pressure_power_penalty_per_bar?: number
  leak_rate_ref_nm3_per_min?: number
  dt_hours?: number | null
  enforce_terminal_pressure?: boolean
  grid_emission_factor_kg_per_kwh?: number | number[] | null
  carbon_price_eur_per_tco2?: number
  peak_threshold_kw?: number | null
  peak_surcharge_eur_per_kwh?: number
}

export interface SteamHeaderInput {
  steam_demand_kw_th: number[]
  electricity_prices_eur_per_mwh?: number[] | null
  gas_price_eur_per_mwh: number | number[]
  p_eb_max_kw_th?: number
  eta_eb?: number
  p_gb_max_kw_th?: number
  eta_gb?: number
  ets_carbon_price_eur_per_tco2?: number | number[]
  gas_emission_factor_kg_per_kwh?: number
  grid_emission_factor_kg_per_kwh?: number | number[] | null
  grid_carbon_price_eur_per_tco2?: number
  accumulator_volume_m3?: number
  p_steam_min_bar?: number
  p_steam_max_bar?: number
  fill_frac?: number
  initial_soc?: number
  dt_hours?: number | null
  eta_charge?: number
  eta_discharge?: number
  standby_loss_per_h?: number
  enforce_terminal_state?: boolean
  baseline_mode?: 'gas_only' | 'no_accumulator'
  max_charge_kw_th?: number | null
  max_discharge_kw_th?: number | null
  flash_condensate_flow_kg_per_h?: number | number[]
  flash_p_high_bar?: number | null
  flash_p_low_bar?: number | null
}

export interface SteamAirFlexRequest {
  environment_id?: number | null
  dt_hours?: number
  electricity_prices_eur_per_mwh?: number[] | null
  grid_emission_factor_kg_per_kwh?: number | number[] | null
  compressed_air?: CompressedAirInput | null
  steam_header?: SteamHeaderInput | null
}

export interface SteamAirFlexResponse {
  hydrated_from_environment: HydratedEnvironmentInfo | null
  status: string
  mode: 'coupled' | 'compressed_air_only' | 'steam_header_only'
  compressed_air: {
    status: string
    compressor_type: string
    baseline: {
      total_cost_eur: number
      peak_power_kw: number
      pressure_bar_g: number[]
      power_kw: number[]
    }
    flexible: {
      total_cost_eur: number
      peak_power_kw: number
      pressure_bar_g: number[]
      power_kw: number[]
    }
    savings: {
      cost_savings_eur: number
      cost_savings_pct: number
      peak_power_shaved_kw: number
    }
    conservation: Record<string, number>
  } | null
  steam_header: {
    status: string
    baseline_mode: string
    accumulator: {
      capacity_kwh_th: number
      steam_mass_capacity_kg: number
      t_sat_min_c: number
      t_sat_max_c: number
    }
    baseline: {
      total_cost_eur: number
      electric_power_kw: number[]
      accumulator_energy_kwh_th: number[]
    }
    flexible: {
      total_cost_eur: number
      electric_power_kw: number[]
      electric_boiler_kw_th: number[]
      gas_boiler_kw_th: number[]
      accumulator_energy_kwh_th: number[]
    }
    savings: {
      cost_savings_eur: number
      cost_savings_pct: number
      accumulator_arbitrage_savings_eur: number
      co2_avoided_tonnes: number
    }
    conservation: Record<string, number>
  } | null
  plant_summary: {
    baseline_total_cost_eur: number
    flexible_total_cost_eur: number
    cost_savings_eur: number
    cost_savings_pct: number
    baseline_electricity_kwh: number
    flexible_electricity_kwh: number
    baseline_gas_fuel_kwh: number
    flexible_gas_fuel_kwh: number
    baseline_co2_tonnes: number
    flexible_co2_tonnes: number
    co2_avoided_tonnes: number
    baseline_peak_electric_kw: number
    flexible_peak_electric_kw: number
    peak_electric_kw_shaved: number
    baseline_electric_power_kw: number[]
    flexible_electric_power_kw: number[]
  }
}

// ─── 3. Municipal Water Pumping & WWTP Biogas CHP ────────────────────────────

export interface WaterPumpInput {
  h_static_m: number
  k_friction_h2_per_m5?: number
  q_max_m3_per_h: number
  q_min_m3_per_h?: number
  q_bep_m3_per_h?: number | null
  eta_pump_bep?: number
  eta_pump_min?: number | null
  eff_drop_coeff?: number
  eta_vfd?: number
  water_density_kg_per_m3?: number
}

export interface WaterReservoirInput {
  capacity_m3: number
  v_min_m3?: number
  v_fire_reserve_m3?: number
  v_max_m3?: number | null
  v_init_m3?: number | null
}

export interface BiogasChpInput {
  inflow_nm3_per_h: number[]
  gasometer_capacity_nm3: number
  g_min_nm3?: number
  g_max_nm3?: number | null
  g_init_nm3?: number | null
  biogas_lhv_kwh_per_nm3?: number
  chp_eta_elec?: number
  chp_eta_th?: number
  chp_p_elec_max_kw: number
  chp_p_elec_min_kw?: number
  chp_var_om_eur_per_kwh?: number
  biogas_emission_factor_kg_per_kwh_elec?: number
}

export interface WaterPumpingRequest {
  environment_id?: number | null
  step_hours?: number
  water_demand_m3_per_h: number[]
  electricity_price_eur_per_kwh: number[]
  export_price_eur_per_kwh?: number[] | null
  pv_generation_kw?: number[] | null
  aux_load_kw?: number[] | null
  grid_emission_factor_kg_per_kwh?: number | number[] | null
  demand_charge_eur_per_kw?: number
  billing_period_steps?: number | null
  allow_grid_export?: boolean
  grid_import_limit_kw?: number | null
  grid_export_limit_kw?: number | null
  pump: WaterPumpInput
  reservoir: WaterReservoirInput
  biogas?: BiogasChpInput | null
}

export interface WaterScheduleResult {
  timeseries: {
    pump_flow_m3_per_h: number[]
    reservoir_volume_m3: number[]
    pump_elec_kw: number[]
    chp_elec_kw: number[]
    biogas_flared_nm3_per_h: number[]
    gasometer_volume_nm3: number[]
    grid_import_kw: number[]
    grid_export_kw: number[]
  }
  summary: {
    energy_cost_eur: number
    demand_charge_eur: number
    total_cost_eur: number
    reservoir_min_observed_m3: number
    specific_energy_kwh_per_m3: number
    peak_grid_import_kw: number
    biogas_flared_nm3: number
    co2_emissions_kg: number
    max_elec_balance_error_kw: number
    reservoir_conservation_error_m3: number
    biogas_conservation_error_nm3: number
  }
}

export interface WaterPumpingResponse {
  hydrated_from_environment: HydratedEnvironmentInfo | null
  step_hours: number
  horizon_steps: number
  v_min_effective_m3: number
  biogas_enabled: boolean
  baseline: WaterScheduleResult
  flexible: WaterScheduleResult
  kpis: {
    baseline_total_cost_eur: number
    flexible_total_cost_eur: number
    cost_savings_eur: number
    cost_savings_pct: number
    energy_cost_savings_eur: number
    demand_charge_savings_eur: number
    baseline_peak_import_kw: number
    flexible_peak_import_kw: number
    peak_demand_reduction_kw: number
    peak_demand_reduction_pct: number
    biogas_self_sufficiency_delta: number
    flared_biogas_reduction_nm3: number
    co2_reduction_kg: number
    fire_reserve_respected: boolean
    cost_dominant: boolean
  }
}

// ─── 4. Urban Street Lighting (EN 13201) & Battery-Swap Cabinets ─────────────

export interface StreetLightingInput {
  num_luminaires?: number
  rated_power_w?: number
  standby_power_w?: number
  core_loss_fraction?: number
  droop_quadratic_coeff?: number
  nominal_power_factor?: number
  pf_loss_coeff?: number
  daytime_standby_enabled?: boolean
  nominal_class?: string
  max_class_step_down?: number
  min_safety_class?: string | null
  min_safety_dim_fraction?: number | null
  baseline_dim_fraction?: number
  max_dr_dim_step?: number
  dr_enabled?: boolean
  dr_event_mask?: boolean | boolean[] | null
  dr_price_threshold_eur_kwh?: number | null
  dr_disutility_eur_kwh?: number | number[] | null
  traffic_index?: number | number[] | null
  traffic_step_thresholds?: number[]
  active_classes?: string[] | null
  is_dark?: boolean | boolean[] | null
  solar_elevation_deg?: number[] | null
  latitude_deg?: number | null
  longitude_deg?: number | null
  day_of_year?: number
  start_hour_utc?: number
  twilight_threshold_deg?: number
}

export interface SwapCabinetInput {
  num_bays?: number
  pack_capacity_kwh?: number
  slot_charge_rate_kw?: number
  cabinet_feeder_cap_kw?: number | number[] | null
  charging_efficiency?: number
  self_discharge_rate_per_hour?: number
  returned_pack_soc_fraction?: number
  swap_demand_packs?: number | number[]
  min_reserve_packs?: number | number[]
  min_reserve_packs_series?: number[] | null
  initial_soc_kwh?: number | null
  initial_ready_packs?: number | null
  terminal_soc_min_kwh?: number | null
  terminal_soc_max_kwh?: number | null
  terminal_ready_packs_min?: number | null
  terminal_ready_packs_max?: number | null
  allow_shortage?: boolean
  shortage_penalty_eur_per_pack?: number
  shortage_penalty_eur_kwh?: number | null
}

export interface MunicipalFeederInput {
  import_cap_kw?: number | number[] | null
  export_cap_kw?: number | number[] | null
  pv_generation_kw?: number | number[] | null
  export_price_eur_kwh?: number | number[] | null
  allow_pv_curtailment?: boolean
}

export interface UrbanPublicFlexRequest {
  environment_id?: number | null
  dt_hours?: number
  import_price_eur_kwh: number[]
  co2_intensity_kg_per_kwh?: number | number[] | null
  imbalance_price_eur_kwh?: number | number[]
  include_imbalance_in_objective?: boolean
  street_lighting?: StreetLightingInput | null
  swap_cabinet: SwapCabinetInput
  feeder?: MunicipalFeederInput | null
}

export interface UrbanPublicFlexResponse {
  hydrated_from_environment: HydratedEnvironmentInfo | null
  series: {
    is_dark: boolean[]
    lighting_active_class: string[]
    lighting_baseline_kw: number[]
    lighting_adaptive_kw: number[]
    lighting_flexible_kw: number[]
    lighting_safety_floor_dim: number[]
    lighting_flexible_dim: number[]
    lighting_dr_curtailment_kw: number[]
    cabinet_baseline_charge_kw: number[]
    cabinet_flexible_charge_kw: number[]
    cabinet_baseline_soc_kwh: number[]
    cabinet_flexible_soc_kwh: number[]
    cabinet_baseline_ready_packs: number[]
    cabinet_flexible_ready_packs: number[]
    pv_generation_kw: number[]
    feeder_baseline_import_kw: number[]
    feeder_flexible_import_kw: number[]
    feeder_uncontrolled_import_kw: number[]
    shadow_price_eur_kwh: number[]
  }
  kpis: {
    baseline_cost_eur: number
    flexible_cost_eur: number
    cost_savings_eur: number
    uncontrolled_baseline_cost_eur: number
    total_municipal_cost_savings_eur: number
    lighting_energy_savings_kwh: number
    lighting_peak_reduction_kw: number
    baseline_peak_import_kw: number
    flexible_peak_import_kw: number
    peak_demand_shaving_kw: number
    total_municipal_peak_shaving_kw: number
    co2_savings_kg: number
    total_municipal_co2_savings_kg: number
    baseline_sla_fulfillment_rate: number
    flexible_sla_fulfillment_rate: number
    en13201_safety_compliance_rate: number
    feeder_import_cap_compliance_rate: number
    pv_self_consumption_rate: number
  }
  lighting_summary: Record<string, number>
  cabinet_summary: Record<string, number>
}

// ─── API Client Functions ────────────────────────────────────────────────────

export function runFuelSwitchingEts(
  token: string,
  payload: FuelSwitchingEtsRequest,
  signal?: AbortSignal,
): Promise<FuelSwitchingEtsResponse> {
  return apiFetch<FuelSwitchingEtsResponse>('/industrial-municipal/fuel-switching-ets', {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
    signal,
  })
}

export function runSteamAirFlex(
  token: string,
  payload: SteamAirFlexRequest,
  signal?: AbortSignal,
): Promise<SteamAirFlexResponse> {
  return apiFetch<SteamAirFlexResponse>('/industrial-municipal/steam-air-flex', {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
    signal,
  })
}

export function runWaterPumping(
  token: string,
  payload: WaterPumpingRequest,
  signal?: AbortSignal,
): Promise<WaterPumpingResponse> {
  return apiFetch<WaterPumpingResponse>('/industrial-municipal/water-pumping', {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
    signal,
  })
}

export function runUrbanPublicFlex(
  token: string,
  payload: UrbanPublicFlexRequest,
  signal?: AbortSignal,
): Promise<UrbanPublicFlexResponse> {
  return apiFetch<UrbanPublicFlexResponse>('/industrial-municipal/urban-public-flex', {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
    signal,
  })
}
