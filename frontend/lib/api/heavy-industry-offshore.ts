import { apiFetch } from '@/lib/api/core'

export type FloatOrSeries = number | number[]

export interface HydrationProvenance {
  environment_id: number
  environment_name: string
  country: string
  kw_to_mw_factor: number
  applied_fields: Record<string, unknown>
  notes: string[]
}

// ---------------------------------------------------------------------------
// 1. TMP Pulp Refiner + Hybrid Drying Kiln Portfolio
// ---------------------------------------------------------------------------

export interface TmpRefinerConfig {
  pulp_draw_adt_per_h?: FloatOrSeries
  specific_energy_mwh_per_adt?: number
  min_refiner_load_mw?: FloatOrSeries
  max_refiner_load_mw?: FloatOrSeries
  standby_power_mw?: number
  chest_min_adt?: number
  chest_max_adt?: number
  chest_initial_adt?: number
  chest_terminal_target_adt?: number
  chest_terminal_min_adt?: number
  chest_terminal_max_adt?: number
  retention_alpha?: number
  decay_rate_per_h?: number
  steam_recovery_mwh_th_per_mwh_e?: number
  steam_value_eur_per_mwh_th?: FloatOrSeries
  grid_emission_factor_tco2_per_mwh?: FloatOrSeries
  steam_displaced_emission_factor_tco2_per_mwh_th?: number
}

export interface DryingKilnConfig {
  dry_mass_tonnes?: number
  initial_moisture?: number
  critical_moisture?: number
  equilibrium_moisture?: number
  target_final_moisture?: number
  min_final_moisture?: number
  page_exponent_n?: number
  latent_heat_mwh_per_tonne?: number
  evaporation_efficiency?: number
  electric_max_thermal_mw?: FloatOrSeries
  electric_cop?: FloatOrSeries
  gas_max_thermal_mw?: FloatOrSeries
  gas_efficiency?: number
  kiln_min_thermal_mw?: FloatOrSeries
  kiln_max_thermal_mw?: FloatOrSeries
  ambient_temp_c?: FloatOrSeries
  max_product_temp_c?: number
  thermal_resistance_c_per_mw?: number
  grid_emission_factor_tco2_per_mwh?: FloatOrSeries
  gas_emission_factor_tco2_per_mwh?: number
  baseline_fuel_mode?: 'gas_first' | 'electric_first'
}

export interface KilnTmpPortfolioRequest {
  environment_id?: number
  electricity_prices_eur_per_mwh: number[]
  gas_prices_eur_per_mwh: FloatOrSeries
  dt_h?: number
  feeder_cap_mw?: FloatOrSeries
  grid_emission_factor_tco2_per_mwh?: FloatOrSeries
  gas_emission_factor_tco2_per_mwh?: number
  steam_value_eur_per_mwh_th?: FloatOrSeries
  steam_displaced_emission_factor_tco2_per_mwh_th?: number
  tmp: TmpRefinerConfig
  kiln: DryingKilnConfig
}

export interface TmpDispatchSummary {
  refiner_power_mw: number[]
  pulp_production_adt: number[]
  chest_level_adt: number[]
  electricity_mwh: number[]
  steam_recovered_mwh_th: number[]
  total_electricity_mwh: number
  total_pulp_produced_adt: number
  total_steam_recovered_mwh_th: number
  electricity_cost_eur: number
  steam_recovery_value_eur: number
  net_cost_eur: number
  peak_power_mw: number
  co2_net_tco2: number
}

export interface KilnDispatchSummary {
  electric_thermal_mw: number[]
  gas_thermal_mw: number[]
  total_thermal_mw: number[]
  electric_power_mw: number[]
  gas_fuel_mw: number[]
  moisture_profile: number[]
  product_temp_c: number[]
  final_moisture: number
  max_product_temp_c: number
  water_removed_tonnes: number
  total_electricity_mwh: number
  total_gas_mwh: number
  electricity_cost_eur: number
  gas_cost_eur: number
  total_cost_eur: number
  peak_electric_mw: number
  co2_tco2: number
}

export interface PlantSummary {
  total_electric_power_mw: number[]
  peak_electric_mw: number
  total_electricity_mwh: number
  total_gas_mwh: number
  electricity_cost_eur: number
  gas_cost_eur: number
  steam_recovery_value_eur: number
  total_net_cost_eur: number
  co2_net_tco2: number
  max_feeder_utilization_pct: number | null
}

export interface KilnTmpPortfolioResponse {
  status: string
  horizon_steps: number
  dt_h: number
  feeder_cap_binding: boolean
  duality_gap_bound_eur: number
  lagrange_multiplier_eur_per_mwh_th: number
  tmp: { optimized: TmpDispatchSummary; baseline: TmpDispatchSummary }
  kiln: { optimized: KilnDispatchSummary; baseline: KilnDispatchSummary }
  plant: { optimized: PlantSummary; baseline: PlantSummary }
  kpis: {
    optimized_cost_eur: number
    baseline_cost_eur: number
    cost_savings_eur: number
    cost_savings_pct: number
    electricity_cost_savings_eur: number
    gas_cost_savings_eur: number
    steam_recovery_value_eur: number
    steam_recovery_value_delta_eur: number
    peak_demand_reduction_kw: number
    co2_abatement_tco2: number
    production_quota_met: boolean
    moisture_spec_met: boolean
    temp_safety_met: boolean
    feeder_cap_met: boolean
  }
  hydrated_from_environment: HydrationProvenance | null
}

// ---------------------------------------------------------------------------
// 2. Aluminum Smelter Potline & Steel EAF Interruptible DR
// ---------------------------------------------------------------------------

export interface PotlineHardwareConfig {
  n_pots?: number
  pot_resistance_ohm?: number
  back_emf_v?: number
  rectifier_efficiency?: number
  current_efficiency?: number
  reaction_enthalpy_mwh_per_t_al?: number
  thermal_capacitance_mwh_per_c?: number
  heat_loss_ua_mw_per_c?: number
  t_freeze_c?: number
  t_max_c?: number
  nominal_power_mw?: number
  min_power_mw?: number
  max_power_mw?: number
  ramp_rate_mw_per_min?: number
}

export interface SmelterDispatchConfig {
  potline?: PotlineHardwareConfig
  electricity_prices_eur_per_mwh: number[]
  dt_hours?: FloatOrSeries
  ambient_temp_c?: FloatOrSeries
  initial_bath_temp_c?: number
  t_min_c?: number
  t_max_c?: number
  thermal_reserve_margin_c?: number
  terminal_bath_temp_min_c?: number
  terminal_bath_temp_max_c?: number
  production_opportunity_cost_eur_per_mwh?: FloatOrSeries
  overcurrent_wear_cost_eur_per_mwh?: FloatOrSeries
  fcr_capacity_price_eur_per_mw_h?: FloatOrSeries
  mfrr_up_capacity_price_eur_per_mw_h?: FloatOrSeries
  mfrr_down_capacity_price_eur_per_mw_h?: FloatOrSeries
  grid_carbon_intensity_kg_per_mwh?: FloatOrSeries
}

export interface EafHeatModeConfig {
  name: string
  power_profile_mw: number[]
  overhead_eur?: number
}

export interface EafBatchConfig {
  electricity_prices_eur_per_mwh: number[]
  dt_hours?: FloatOrSeries
  tonnes_per_heat?: number
  target_heats?: number
  target_tonnes?: number
  heat_modes?: EafHeatModeConfig[]
  heat_power_profile_mw?: number[]
  min_turnaround_steps?: number
  idle_power_mw?: number
  base_site_load_mw?: FloatOrSeries
  transformer_cap_mw?: FloatOrSeries
  peak_demand_charge_eur_per_mw?: number
  interruptible_event_mask?: boolean[]
  event_power_cap_mw?: FloatOrSeries
  event_payment_eur_per_mwh?: FloatOrSeries
  event_reference_power_mw?: number
  interruptible_reserve_price_eur_per_mw_h?: FloatOrSeries
  min_interruptible_power_mw?: number
  max_interruptible_mw?: number
  grid_carbon_intensity_kg_per_mwh?: FloatOrSeries
}

export interface SmelterEafInterruptibleRequest {
  environment_id?: number
  smelter?: SmelterDispatchConfig
  eaf?: EafBatchConfig
}

export interface ReserveProductHeadroom {
  delivery_duration_hours: number
  full_activation_time_seconds: number
  thermal_safe_min_power_mw: number
  thermal_safe_max_power_mw: number
  ramp_limited_mw: number
  upward_mw: number
  downward_mw: number
  symmetric_mw: number
  eligible_upward: boolean
  eligible_downward: boolean
  eligible_symmetric: boolean
}

export interface SmelterEafInterruptibleResponse {
  smelter: {
    schedule: {
      power_ac_mw: number[]
      bath_temp_c: number[]
      fcr_mw: number[]
      mfrr_up_mw: number[]
      mfrr_down_mw: number[]
      curtailment_mw: number[]
      boost_mw: number[]
      baseline_power_ac_mw: number[]
      baseline_bath_temp_c: number[]
    }
    economics: {
      optimized_net_cost_eur: number
      baseline_net_cost_eur: number
      net_cost_savings_eur: number
      electricity_cost_savings_eur: number
      total_reserve_revenue_eur: number
      fcr_capacity_revenue_eur: number
      mfrr_up_capacity_revenue_eur: number
      mfrr_down_capacity_revenue_eur: number
      negative_price_absorption_mwh: number
      dispatch_economics_parity_error_eur: number
    }
    kpis: {
      baseline_peak_mw: number
      optimized_peak_mw: number
      peak_reduction_mw: number
      avoided_co2_tco2e: number
      min_bath_temp_c: number
      max_bath_temp_c: number
      freeze_out_safety_margin_c: number
      superheat_safety_margin_c: number
    }
  } | null
  smelter_headroom: {
    freeze_out: {
      shed_power_mw: number
      equilibrium_shed_temp_c: number | null
      freeze_out_reachable: boolean
      max_safe_trip_duration_hours: number | null
      max_safe_trip_duration_minutes: number | null
      initial_freeze_margin_c: number
    }
    thermal_recovery: {
      recovery_feasible: boolean
      recovery_duration_hours: number | null
      recovery_energy_mwh: number | null
    }
    reserve_headroom: Record<string, ReserveProductHeadroom>
  } | null
  eaf: {
    schedule: {
      power_mw: number[]
      total_site_power_mw: number[]
      state: string[]
      interruptible_curtailment_mw: number[]
      baseline_power_mw: number[]
      baseline_total_site_power_mw: number[]
    }
    economics: {
      optimized_net_cost_eur: number
      baseline_net_cost_eur: number
      net_cost_savings_eur: number
      electricity_cost_savings_eur: number
      optimized_interruptible_revenue_eur: number
      optimized_peak_charge_eur: number
      baseline_peak_charge_eur: number
      dispatch_economics_parity_error_eur: number
    }
    kpis: {
      target_heats: number
      scheduled_heats: number
      produced_tonnes: number
      baseline_peak_mw: number
      optimized_peak_mw: number
      peak_reduction_mw: number
      avoided_co2_tco2e: number
      event_slots_compliant: number
      total_event_slots: number
    }
  } | null
  portfolio_kpis: {
    optimized_net_cost_eur: number
    baseline_net_cost_eur: number
    net_cost_savings_eur: number
    electricity_cost_savings_eur: number
    total_reserve_and_interruptible_revenue_eur: number
    baseline_peak_mw: number
    optimized_peak_mw: number
    peak_reduction_mw: number
    avoided_co2_tco2e: number
    freeze_out_safety_margin_c: number | null
    max_dispatch_economics_parity_error_eur: number
  }
  hydrated_from_environment: HydrationProvenance | null
}

// ---------------------------------------------------------------------------
// 3. Offshore Wind + Floating PV + BESS + H2 Hybrid Export Park
// ---------------------------------------------------------------------------

export interface OffshoreHybridParkRequest {
  environment_id?: number
  generation: {
    wind_speed_m_s: number[]
    wind_rated_mw: number
    fpv_dc_capacity_mw?: number
    fpv_ac_capacity_mw?: number
    irradiance_w_m2?: FloatOrSeries
    ambient_temp_c?: FloatOrSeries
    sea_surface_temp_c?: FloatOrSeries
    significant_wave_height_m?: FloatOrSeries
  }
  cable: {
    technology: 'hvac' | 'hvdc_vsc'
    cable_length_km: number
    n_circuits?: number
    rated_current_a: number
    resistance_ohm_per_km: number
    export_pwl_segments?: number
    voltage_kv?: number
    capacitance_uf_per_km?: number
    reactive_compensation_fraction?: number
    dc_voltage_kv?: number
    n_converter_stations?: number
    converter_rated_mw?: number
  }
  spot_price_eur_per_mwh: number[]
  dt_hours?: FloatOrSeries
  export_var_cost_eur_per_mwh?: number
  include_cable_no_load_cost?: boolean
  electrolyser?: {
    location?: 'offshore' | 'onshore'
    max_power_mw?: number
    nominal_load_fraction?: number
    sec_nominal_kwh_per_kg?: number
    sec_overload_kwh_per_kg?: number
    h2_price_eur_per_kg?: FloatOrSeries
    var_om_eur_per_kg?: number
  }
  bess?: {
    capacity_mwh?: number
    min_soc_mwh?: number
    max_soc_mwh?: number
    initial_soc_mwh?: number
    terminal_min_soc_mwh?: number
    terminal_max_soc_mwh?: number
    max_charge_mw?: number
    max_discharge_mw?: number
    charge_efficiency?: number
    discharge_efficiency?: number
    charge_degradation_eur_per_mwh?: number
    discharge_degradation_eur_per_mwh?: number
  }
  h2_buffer?: {
    h2_offtake_price_eur_per_kg?: FloatOrSeries
    h2_offtake_demand_kg?: FloatOrSeries
    capacity_kg?: number
    min_inventory_kg?: number
    max_inventory_kg?: number
    initial_inventory_kg?: number
    max_injection_kg_per_h?: number
    max_withdrawal_kg_per_h?: number
  }
  economics?: {
    discount_rate?: number
    project_lifetime_years?: number
    fpv_capex_eur?: number
    bess_capex_eur?: number
    electrolyser_capex_eur?: number
    h2_buffer_capex_eur?: number
    fpv_fixed_om_eur_per_yr?: number
    bess_fixed_om_eur_per_yr?: number
    electrolyser_fixed_om_eur_per_yr?: number
    h2_buffer_fixed_om_eur_per_yr?: number
    grid_emission_factor_tco2e_per_mwh?: number
  }
}

export interface OffshoreHybridParkResponse {
  generation: {
    n_steps: number
    wind_power_mw: number[]
    fpv_power_mw: number[]
    hybrid_power_mw: number[]
    wind_energy_mwh: number
    fpv_energy_mwh: number
    hybrid_energy_mwh: number
    fpv_water_cooling_gain_mwh: number
    wind_capacity_factor: number
    fpv_capacity_factor: number
    hybrid_capacity_factor: number
    complementarity_index: number
  }
  cable: {
    technology: string
    effective_active_capacity_mw: number[]
    mean_effective_capacity_mw: number
    total_loss_mwh: number
    loss_pct_of_sent: number
    cable_load_factor: number
  }
  baseline: {
    net_revenue_eur: number
    total_curtailed_mwh: number
    cable_load_factor: number
    total_export_delivered_mwh: number
  }
  dispatch: {
    bess_soc_mwh: number[]
    bess_charge_mwh: number[]
    bess_discharge_mwh: number[]
    export_sent_mwh: number[]
    export_delivered_mwh: number[]
    grid_sold_mwh: number[]
    electrolyser_mwh: number[]
    h2_production_kg: number[]
    curtailed_mwh: number[]
    total_h2_production_tonnes: number
    total_curtailed_mwh: number
    curtailment_rate_pct: number
    cable_load_factor: number
    electrolyser_load_factor: number
    effective_sec_kwh_per_kg: number | null
    net_dispatch_revenue_eur: number
  }
  h2_buffer_dispatch: {
    h2_inventory_kg: number[]
    h2_injected_kg: number[]
    h2_withdrawn_kg: number[]
    h2_offtake_sold_kg: number[]
    total_offtake_sold_kg: number
    net_offtake_revenue_eur: number
    buffer_uplift_eur: number
  } | null
  economics: {
    baseline_net_revenue_eur: number
    hybrid_net_revenue_eur: number
    net_revenue_gain_eur: number
    annualized_net_revenue_gain_eur: number
    incremental_npv_eur: number
    h2_production_tonnes: number
    annualized_h2_production_tonnes_per_yr: number
    lcoh_capex_eur_per_kg: number
    lcoh_fixed_om_eur_per_kg: number
    lcoh_var_om_eur_per_kg: number
    lcoh_electricity_opportunity_eur_per_kg: number
    lcoh_direct_eur_per_kg: number | null
    lcoh_total_eur_per_kg: number | null
    baseline_curtailed_mwh: number
    hybrid_curtailed_mwh: number
    avoided_curtailment_mwh: number
    avoided_curtailment_pct: number
    subsea_cable_load_factor_baseline: number
    subsea_cable_load_factor_hybrid: number
    subsea_cable_load_factor_uplift_pct: number
    avoided_co2_delta_tco2e: number
    baseline_dominance_verified: boolean
  }
  hydrated_from_environment: HydrationProvenance | null
}

// ---------------------------------------------------------------------------
// API Functions
// ---------------------------------------------------------------------------

export function optimizeKilnTmpPortfolio(
  payload: KilnTmpPortfolioRequest,
  token: string,
  signal?: AbortSignal,
): Promise<KilnTmpPortfolioResponse> {
  return apiFetch<KilnTmpPortfolioResponse>(
    '/heavy-industry-offshore/kiln-tmp-portfolio',
    {
      method: 'POST',
      token,
      signal,
      body: JSON.stringify(payload),
    },
  )
}

export function evaluateSmelterEafInterruptible(
  payload: SmelterEafInterruptibleRequest,
  token: string,
  signal?: AbortSignal,
): Promise<SmelterEafInterruptibleResponse> {
  return apiFetch<SmelterEafInterruptibleResponse>(
    '/heavy-industry-offshore/smelter-eaf-interruptible',
    {
      method: 'POST',
      token,
      signal,
      body: JSON.stringify(payload),
    },
  )
}

export function evaluateOffshoreHybridPark(
  payload: OffshoreHybridParkRequest,
  token: string,
  signal?: AbortSignal,
): Promise<OffshoreHybridParkResponse> {
  return apiFetch<OffshoreHybridParkResponse>(
    '/heavy-industry-offshore/offshore-hybrid-park',
    {
      method: 'POST',
      token,
      signal,
      body: JSON.stringify(payload),
    },
  )
}
