import { apiFetch } from '@/lib/api/core'

export interface HydratedOverrideDetail {
  value: number
  unit: string
  source_kw?: number
  source_asset_type?: string
  source_country?: string
}

export interface HydratedEnvironmentInfo {
  environment_id: number
  environment_name: string
  country: string
  asset_counts: Record<string, number>
  asset_totals_kw: Record<string, number>
  applied_overrides: Record<string, HydratedOverrideDetail>
  unit_conversions?: {
    kw_to_mw_divisor: number
    target_power_unit: string
  }
}

// ---------------------------------------------------------------------------
// Engine 1: Solar Thermal + Stratified PTES (kW_th / kWh / EUR/kWh)
// ---------------------------------------------------------------------------

export interface SolarCollectorInput {
  collector_area_m2: number
  poa_irradiance_w_m2?: number[]
  poa_beam_w_m2?: number[]
  poa_diffuse_w_m2?: number[]
  ambient_temp_c: number | number[]
  mean_fluid_temp_c: number | number[]
  incidence_angle_deg?: number | number[]
  eta0?: number
  a1_w_m2_k?: number
  a2_w_m2_k2?: number
  iam_model?: 'ashrae' | 'ambrosetti' | 'biaxial'
  max_operating_temp_c?: number
  max_collector_power_kw?: number
  pump_electric_fraction?: number
}

export interface PtesInput {
  volume_m3: number
  depth_m?: number
  sidewall_slope_deg?: number
  n_layers?: number
  t_min_c?: number
  t_max_c?: number
  ground_temp_c?: number | number[]
  ptes_max_charge_kw: number
  ptes_max_discharge_kw: number
  eta_charge?: number
  eta_discharge?: number
  initial_soc_fraction?: number
  ptes_min_soc_kwh?: number
  enable_buoyancy_mixing?: boolean
}

export interface SolarPtesRequest {
  environment_id?: number
  dt_hours?: number
  demand_kw: number[]
  electricity_price_eur_per_kwh: number | number[]
  backup_heat_price_eur_per_kwh?: number | number[]
  fuel_price_eur_per_kwh?: number | number[]
  collector: SolarCollectorInput
  ptes: PtesInput
  heat_pump?: {
    max_thermal_kw?: number
    source_temp_c?: number | number[]
    supply_temp_c?: number | number[]
    carnot_efficiency?: number
    min_cop?: number
    max_cop?: number
  }
  backup?: {
    max_power_kw?: number
    efficiency?: number
    emission_factor_kg_per_kwh_fuel?: number
  }
  economics?: {
    collector_capex_eur_per_m2?: number
    ptes_capex_eur_per_m3?: number
    hp_capex_eur_per_kw?: number
    discount_rate?: number
    project_lifetime_years?: number
    grid_emission_factor_kg_per_kwh?: number | number[]
  }
  allow_solar_curtailment?: boolean
  run_stratified_simulation?: boolean
  terminal_mode?: 'free' | 'fixed' | 'bounds'
}

export interface SolarPtesResponse {
  collector: {
    useful_thermal_power_kw: number[]
    total_useful_thermal_kwh: number
    specific_yield_kwh_m2: number
    stagnation_steps: number
  } & Record<string, unknown>
  ptes_geometry: {
    volume_m3: number
    usable_capacity_kwh: number
    n_layers: number
    equivalent_alpha: number
  } & Record<string, unknown>
  stratified_ptes: ({
    layer_temperatures_c: number[][]
  } & Record<string, unknown>) | null
  hp_cop_series: number[]
  dispatch: {
    solar_used_kw: number[]
    ptes_charge_kw: number[]
    ptes_discharge_kw: number[]
    hp_thermal_kw: number[]
    backup_thermal_kw: number[]
    soc_kwh: number[]
    baseline_soc_kwh: number[]
    total_ptes_charged_kwh: number
    total_ptes_discharged_kwh: number
    optimized_cost_eur: number
    baseline_cost_eur: number
    cost_savings_eur: number
    cost_savings_pct: number
  } & Record<string, unknown>
  kpis: {
    solar_fraction_pct: number
    net_demand_solar_fraction_pct: number
    ptes_utilization_efficiency_pct: number
    lcoh_eur_per_mwh: number
    baseline_lcoh_eur_per_mwh: number
    optimized_opex_eur: number
    baseline_opex_eur: number
    opex_savings_eur: number
    co2_savings_tonnes: number
    co2_reduction_pct: number
    max_bus_balance_error_kwh: number
    storage_balance_error_kwh: number
    system_energy_balance_error_kwh: number
  } & Record<string, unknown>
  hydrated_from_environment: HydratedEnvironmentInfo | null
}

// ---------------------------------------------------------------------------
// Engine 2: Deep Geothermal Doublet + Binary ORC (MW_th / MWh / EUR/MWh)
// ---------------------------------------------------------------------------

export interface GeothermalOrcRequest {
  environment_id?: number
  time_series: {
    heat_demand_mw_th: number[]
    electricity_price_eur_per_mwh: number[]
    ambient_temp_c: number | number[]
    dt_hours?: number | number[]
    dh_supply_temp_c?: number | number[]
    dh_return_temp_c?: number | number[]
    brine_prod_temp_c?: number | number[]
    gas_price_eur_per_mwh?: number | number[]
  }
  doublet?: {
    production_temp_c?: number
    min_reinjection_temp_c?: number
    max_flow_rate_m3_h?: number
    esp_efficiency?: number
    flow_segments?: number
  }
  orc?: {
    enabled?: boolean
    cogeneration_mode?: 'parallel' | 'series'
    carnot_fraction?: number
    max_efficiency?: number
    min_brine_inlet_c?: number
  }
  district_heating?: {
    hx_effectiveness?: number
    hp_boost_enabled?: boolean
  }
  auxiliary?: {
    boiler_max_mw_th?: number
    aux_hp_max_mw_th?: number
    aux_hp_cop?: number
  }
  tes?: {
    capacity_mwh_th?: number
    min_soc_mwh_th?: number
    initial_soc_mwh_th?: number
    max_charge_mw_th?: number
    max_discharge_mw_th?: number
  }
  economics?: {
    gas_price_eur_per_mwh?: number
    carbon_price_eur_per_tco2?: number
    project_lifetime_years?: number
  }
  options?: {
    include_timeseries?: boolean
  }
}

export interface GeothermalOrcResponse {
  horizon_steps: number
  total_hours: number
  cogeneration_mode: string
  optimized: {
    total_cost_eur: number
    dispatch?: {
      soc_mwh_th: number[]
      tes_charge_mw_th: number[]
      tes_discharge_mw_th: number[]
      geothermal_heat_mw_th: number[]
      aux_boiler_heat_mw_th: number[]
      aux_hp_heat_mw_th: number[]
      orc_gross_mw_e: number[]
      esp_power_mw_e: number[]
      net_electricity_mw_e: number[]
      reinjection_temp_c: number[]
    }
  } & Record<string, unknown>
  baseline: {
    mode: string
    total_cost_eur: number
  } & Record<string, unknown>
  kpis: {
    optimized_cost_eur: number
    baseline_cost_eur: number
    net_savings_eur: number
    cost_reduction_pct: number
    geothermal_heat_share_pct: number
    orc_gross_electricity_mwh: number
    orc_net_electricity_mwh: number
    esp_parasitic_electricity_mwh: number
    lcoh_eur_per_mwh_th: number
    baseline_lcoh_eur_per_mwh_th: number
    avoided_natural_gas_co2_tco2e: number
    co2_reduction_vs_baseline_tco2e: number
    min_reinjection_temp_c: number
    dispatch_economics_parity_error_eur: number
  } & Record<string, unknown>
  hydrated_from_environment: HydratedEnvironmentInfo | null
}

// ---------------------------------------------------------------------------
// Engine 3: WtE / Biomass CHP Hub (MW_th / MWh / EUR/MWh)
// ---------------------------------------------------------------------------

export interface WteBiomassChpRequest {
  environment_id?: number
  heat_demand_mw: number[]
  dt_hours?: number | number[]
  elec_price_eur_per_mwh?: number | number[]
  ets_price_eur_per_tonne?: number | number[]
  lhv_dry_mj_per_kg?: number | number[]
  moisture_fraction?: number | number[]
  dh_return_temp_c?: number | number[]
  dh_supply_temp_c?: number | number[]
  ambient_temp_c?: number | number[]
  boiler_efficiency?: number
  condensing_electric_efficiency?: number
  back_pressure_cm?: number
  power_loss_cv?: number
  fuel_min_mw?: number
  fuel_max_mw?: number
  fuel_cost_eur_per_tonne?: number | number[]
  gate_fee_eur_per_tonne?: number | number[]
  fossil_fraction?: number
  hp_max_thermal_mw?: number
  aux_boiler_max_mw?: number
  tes_capacity_mwh?: number
  tes_min_soc_mwh?: number
  tes_initial_soc_mwh?: number
  tes_max_charge_mw?: number
  tes_max_discharge_mw?: number
  bunker_capacity_tonnes?: number
  bunker_min_tonnes?: number
  bunker_initial_tonnes?: number
}

export interface WteBiomassChpResponse {
  thermodynamics: {
    mean_lhv_ar_mj_per_kg: number
    mean_flue_gas_dew_point_c: number | null
    hp_cop: number[]
  } & Record<string, unknown>
  chp_polygon: Record<string, unknown>
  dispatch: {
    chp_extraction_heat_mw: number[]
    chp_bypass_heat_mw: number[]
    chp_electric_mw: number[]
    direct_condensation_heat_mw: number[]
    hp_heat_mw: number[]
    aux_boiler_heat_mw: number[]
    tes_soc_mwh: number[]
    tes_charge_mw: number[]
    tes_discharge_mw: number[]
  } & Record<string, unknown>
  baseline_dispatch: Record<string, unknown>
  economics: {
    net_operating_cost_eur: number
    net_margin_eur: number
  } & Record<string, unknown>
  baseline_economics: {
    net_operating_cost_eur: number
    net_margin_eur: number
  } & Record<string, unknown>
  kpis: {
    optimized_net_cost_eur: number
    baseline_net_cost_eur: number
    cost_savings_eur: number
    cost_savings_pct: number
    optimized_net_margin_eur: number
    baseline_net_margin_eur: number
    recovered_total_condensation_heat_mwh: number
    fuel_utilization_gain_pp: number
    fossil_ets_co2_savings_tonnes: number
    aux_boiler_displaced_mwh: number
    mean_hp_cop: number
    negative_price_hours: number
  } & Record<string, unknown>
  emissions: Record<string, unknown>
  bunker: Record<string, unknown>
  solver_diagnostics: {
    dp_vs_economics_gap_eur: number
    dispatch_vs_economics_gap_eur: number
    max_heat_balance_error_mw: number
    max_tes_balance_error_mwh: number
  } & Record<string, unknown>
  hydrated_from_environment: HydratedEnvironmentInfo | null
}

// ---------------------------------------------------------------------------
// Engine 4: Dutch Horticultural Greenhouse Hub (kW / kWh / EUR/kWh / step_hours)
// ---------------------------------------------------------------------------

export interface GreenhouseHubRequest {
  environment_id?: number
  step_hours: number
  start_hour_of_day?: number
  outdoor_temp_c: number[]
  solar_irradiance_w_m2: number[]
  elec_price_eur_per_kwh: number[]
  elec_export_price_eur_per_kwh?: number | number[]
  gas_price_eur_per_kwh?: number | number[]
  indoor_temp_setpoint_c?: number | number[]
  grid_co2_kg_per_kwh?: number | number[]
  greenhouse?: {
    floor_area_m2?: number
    co2_dosing_g_per_m2_h?: number
  }
  lighting?: {
    led_max_kw?: number
    dli_target_mol_m2_day?: number
    photoperiod_start_hour?: number
    photoperiod_end_hour?: number
  }
  chp?: {
    p_elec_max_kw?: number
    eta_elec?: number
    eta_th?: number
  }
  thermal_buffer?: {
    capacity_kwh_th?: number
    soc_min?: number
    soc_max?: number
    soc_init?: number
  }
  heat_pump?: {
    max_th_kw?: number
    cop_nominal?: number
    use_ambient_cop?: boolean
    ref_outdoor_temp_c?: number
    supply_temp_c?: number
  }
  aux_boiler?: {
    eta_boiler?: number
    max_th_kw?: number
  }
  co2?: {
    pure_co2_eur_per_kg?: number
  }
}

export interface GreenhouseHubResponse {
  horizon: {
    n_steps: number
    step_hours: number
    n_days: number
  }
  lighting: {
    baseline_led_kw: number[]
    flexible_led_kw: number[]
    lighting_cost_savings_eur: number
    baseline_dli_satisfaction_rate: number
    flexible_dli_satisfaction_rate: number
  } & Record<string, unknown>
  baseline: {
    timeseries: {
      heat_demand_kw: number[]
      led_kw: number[]
      aux_boiler_th_kw: number[]
      grid_import_kw: number[]
    } & Record<string, unknown>
    kpis: {
      net_cost_eur: number
      co2_purchased_kg: number
    } & Record<string, unknown>
  }
  flexible: {
    timeseries: {
      heat_demand_kw: number[]
      led_kw: number[]
      hp_th_kw: number[]
      chp_elec_kw: number[]
      chp_th_kw: number[]
      aux_boiler_th_kw: number[]
      buffer_soc: number[]
      buffer_energy_kwh: number[]
      grid_import_kw: number[]
      grid_export_kw: number[]
      co2_from_chp_kg: number[]
      co2_purchased_kg: number[]
    } & Record<string, unknown>
    kpis: {
      net_cost_eur: number
      spark_spread_export_revenue_eur: number
      co2_enrichment_coverage: number
    } & Record<string, unknown>
  }
  deltas: {
    net_cost_savings_eur: number
    net_cost_savings_pct: number
    lighting_cost_savings_eur: number
    spark_spread_export_revenue_eur: number
    pure_co2_avoided_kg: number
    net_co2_emissions_delta_kg: number
  } & Record<string, unknown>
  conservation: {
    all_balanced: boolean
  } & Record<string, unknown>
  hydrated_from_environment: HydratedEnvironmentInfo | null
}

// ---------------------------------------------------------------------------
// API Client Functions
// ---------------------------------------------------------------------------

export function runSolarPtesDispatch(
  token: string,
  payload: SolarPtesRequest,
  signal?: AbortSignal,
): Promise<SolarPtesResponse> {
  return apiFetch<SolarPtesResponse>('/renewable-thermal-hubs/solar-ptes', {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
    signal,
  })
}

export function runGeothermalOrcDispatch(
  token: string,
  payload: GeothermalOrcRequest,
  signal?: AbortSignal,
): Promise<GeothermalOrcResponse> {
  return apiFetch<GeothermalOrcResponse>('/renewable-thermal-hubs/geothermal-orc', {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
    signal,
  })
}

export function runWteBiomassChpDispatch(
  token: string,
  payload: WteBiomassChpRequest,
  signal?: AbortSignal,
): Promise<WteBiomassChpResponse> {
  return apiFetch<WteBiomassChpResponse>('/renewable-thermal-hubs/wte-biomass-chp', {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
    signal,
  })
}

export function runGreenhouseHubSimulation(
  token: string,
  payload: GreenhouseHubRequest,
  signal?: AbortSignal,
): Promise<GreenhouseHubResponse> {
  return apiFetch<GreenhouseHubResponse>('/renewable-thermal-hubs/greenhouse-hub', {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
    signal,
  })
}

// ---------------------------------------------------------------------------
// Explicitly Labelled Sample Presets (Planning & Simulation Demos)
// ---------------------------------------------------------------------------

export function buildSolarPtesPreset(overrides?: {
  collectorAreaM2?: number
  ptesVolumeM3?: number
  ptesMaxPowerKw?: number
  hpMaxThermalKw?: number
  environmentId?: number
}): SolarPtesRequest {
  const horizon = 48
  const poa = Array.from({ length: horizon }, (_, h) => {
    const hour = h % 24
    return hour >= 6 && hour <= 18
      ? Math.round(Math.max(0, 780 * Math.sin((Math.PI * (hour - 6)) / 12)) * 100) / 100
      : 0
  })
  const demand = Array.from({ length: horizon }, (_, h) => {
    const hour = h % 24
    return Math.round((420 + 170 * Math.cos((2 * Math.PI * (hour - 20)) / 24)) * 100) / 100
  })
  const elecPrice = Array.from({ length: horizon }, (_, h) => {
    const hour = h % 24
    if ([1, 2, 3, 4, 12, 13, 14].includes(hour)) return 0.055
    if ([17, 18, 19, 20].includes(hour)) return 0.24
    return 0.14
  })
  const ambient = Array.from({ length: horizon }, (_, h) => {
    const hour = h % 24
    return Math.round((10.5 + 5.5 * Math.sin((2 * Math.PI * (hour - 8)) / 24)) * 100) / 100
  })
  const ptesPower = overrides?.ptesMaxPowerKw ?? 2500

  return {
    ...(overrides?.environmentId ? { environment_id: overrides.environmentId } : {}),
    dt_hours: 1.0,
    demand_kw: demand,
    electricity_price_eur_per_kwh: elecPrice,
    fuel_price_eur_per_kwh: 0.085,
    collector: {
      collector_area_m2: overrides?.collectorAreaM2 ?? 6500,
      poa_irradiance_w_m2: poa,
      ambient_temp_c: ambient,
      mean_fluid_temp_c: 60.0,
    },
    ptes: {
      volume_m3: overrides?.ptesVolumeM3 ?? 25000,
      depth_m: 15.0,
      sidewall_slope_deg: 30.0,
      n_layers: 6,
      ptes_max_charge_kw: ptesPower,
      ptes_max_discharge_kw: ptesPower,
      initial_soc_fraction: 0.0,
    },
    heat_pump: {
      max_thermal_kw: overrides?.hpMaxThermalKw ?? 600,
      source_temp_c: 45.0,
      supply_temp_c: 75.0,
    },
    backup: {
      max_power_kw: 1400,
      efficiency: 0.9,
    },
    economics: {
      project_lifetime_years: 25,
    },
    run_stratified_simulation: true,
  }
}

export function buildGeothermalOrcPreset(overrides?: {
  cogenerationMode?: 'parallel' | 'series'
  productionTempC?: number
  maxFlowRateM3H?: number
  tesCapacityMwhTh?: number
  environmentId?: number
}): GeothermalOrcRequest {
  const horizon = 48
  const demand = Array.from({ length: horizon }, (_, h) => {
    const hour = h % 24
    return Math.round((9.2 + 3.4 * Math.sin((2 * Math.PI * (hour - 5)) / 24)) * 1000) / 1000
  })
  const prices = Array.from({ length: horizon }, (_, h) => {
    const hour = h % 24
    if ([1, 2, 3, 4].includes(hour)) return 18.0
    if ([17, 18, 19, 20].includes(hour)) return 138.0
    return 68.0
  })
  const ambient = Array.from({ length: horizon }, (_, h) => {
    const hour = h % 24
    return Math.round((6.5 + 4.0 * Math.sin((2 * Math.PI * (hour - 9)) / 24)) * 100) / 100
  })
  const tesCap = overrides?.tesCapacityMwhTh ?? 80
  const tesMin = Math.min(5, tesCap * 0.1)
  const tesInit = Math.min(tesCap, Math.max(tesMin, tesCap * 0.45))

  return {
    ...(overrides?.environmentId ? { environment_id: overrides.environmentId } : {}),
    time_series: {
      heat_demand_mw_th: demand,
      electricity_price_eur_per_mwh: prices,
      ambient_temp_c: ambient,
      dt_hours: 1.0,
      dh_supply_temp_c: 82.0,
      dh_return_temp_c: 48.0,
    },
    doublet: {
      production_temp_c: overrides?.productionTempC ?? 138.0,
      min_reinjection_temp_c: 52.0,
      max_flow_rate_m3_h: overrides?.maxFlowRateM3H ?? 220.0,
    },
    orc: {
      enabled: true,
      cogeneration_mode: overrides?.cogenerationMode ?? 'parallel',
    },
    auxiliary: {
      boiler_max_mw_th: 22.0,
      aux_hp_max_mw_th: 6.5,
      aux_hp_cop: 3.3,
    },
    tes: {
      capacity_mwh_th: tesCap,
      min_soc_mwh_th: tesMin,
      initial_soc_mwh_th: tesInit,
      max_charge_mw_th: 14.0,
      max_discharge_mw_th: 14.0,
    },
    economics: {
      gas_price_eur_per_mwh: 42.0,
      carbon_price_eur_per_tco2: 78.0,
      project_lifetime_years: 30,
    },
    options: {
      include_timeseries: true,
    },
  }
}

export function buildWteBiomassChpPreset(overrides?: {
  moistureFraction?: number
  etsPriceEurPerTonne?: number
  fuelMaxMw?: number
  tesCapacityMwh?: number
  environmentId?: number
}): WteBiomassChpRequest {
  const horizon = 48
  const demand = Array.from({ length: horizon }, (_, h) => {
    const hour = h % 24
    return Math.round((24.0 + 7.5 * Math.cos((2 * Math.PI * (hour - 8)) / 24)) * 1000) / 1000
  })
  const prices = Array.from({ length: horizon }, (_, h) => {
    const hour = h % 24
    if ([2, 3, 4].includes(hour)) return -12.0
    if ([17, 18, 19, 20].includes(hour)) return 124.0
    return 62.0
  })
  const fuelMax = overrides?.fuelMaxMw ?? 58.0
  const fuelMin = Math.min(15.0, fuelMax)
  const tesCap = overrides?.tesCapacityMwh ?? 110.0
  const tesMin = Math.min(10.0, tesCap * 0.1)
  const tesInit = Math.min(tesCap, Math.max(tesMin, tesCap * 0.45))

  return {
    ...(overrides?.environmentId ? { environment_id: overrides.environmentId } : {}),
    heat_demand_mw: demand,
    dt_hours: 1.0,
    elec_price_eur_per_mwh: prices,
    ets_price_eur_per_tonne: overrides?.etsPriceEurPerTonne ?? 82.0,
    moisture_fraction: overrides?.moistureFraction ?? 0.36,
    dh_return_temp_c: 44.0,
    dh_supply_temp_c: 84.0,
    boiler_efficiency: 0.88,
    condensing_electric_efficiency: 0.28,
    back_pressure_cm: 0.35,
    power_loss_cv: 0.15,
    fuel_min_mw: fuelMin,
    fuel_max_mw: fuelMax,
    hp_max_thermal_mw: 11.0,
    aux_boiler_max_mw: 28.0,
    tes_capacity_mwh: tesCap,
    tes_min_soc_mwh: tesMin,
    tes_initial_soc_mwh: tesInit,
    tes_max_charge_mw: 22.0,
    tes_max_discharge_mw: 22.0,
  }
}

export function buildGreenhouseHubPreset(overrides?: {
  floorAreaM2?: number
  dliTargetMolM2Day?: number
  chpMaxKw?: number
  bufferCapacityKwhTh?: number
  environmentId?: number
}): GreenhouseHubRequest {
  const horizon = 48
  const outdoor = Array.from({ length: horizon }, (_, h) => {
    const hour = h % 24
    return Math.round((4.5 + 3.5 * Math.sin((2 * Math.PI * (hour - 9)) / 24)) * 100) / 100
  })
  const solar = Array.from({ length: horizon }, (_, h) => {
    const hour = h % 24
    return hour >= 7 && hour <= 17
      ? Math.round(Math.max(0, 420 * Math.sin((Math.PI * (hour - 7)) / 10)) * 100) / 100
      : 0
  })
  const elecImport = Array.from({ length: horizon }, (_, h) => {
    const hour = h % 24
    if ([1, 2, 3, 4, 13, 14].includes(hour)) return 0.05
    if ([17, 18, 19, 20].includes(hour)) return 0.28
    return 0.14
  })
  const elecExport = elecImport.map((p) => Math.round(p * 0.9 * 10000) / 10000)

  return {
    ...(overrides?.environmentId ? { environment_id: overrides.environmentId } : {}),
    step_hours: 1.0,
    outdoor_temp_c: outdoor,
    solar_irradiance_w_m2: solar,
    elec_price_eur_per_kwh: elecImport,
    elec_export_price_eur_per_kwh: elecExport,
    gas_price_eur_per_kwh: 0.055,
    indoor_temp_setpoint_c: 20.0,
    greenhouse: {
      floor_area_m2: overrides?.floorAreaM2 ?? 10000,
      co2_dosing_g_per_m2_h: 8.0,
    },
    lighting: {
      led_max_kw: 850,
      dli_target_mol_m2_day: overrides?.dliTargetMolM2Day ?? 16.0,
      photoperiod_start_hour: 4.0,
      photoperiod_end_hour: 22.0,
    },
    chp: {
      p_elec_max_kw: overrides?.chpMaxKw ?? 1000,
      eta_elec: 0.42,
      eta_th: 0.46,
    },
    thermal_buffer: {
      capacity_kwh_th: overrides?.bufferCapacityKwhTh ?? 5500,
      soc_min: 0.1,
      soc_max: 0.95,
      soc_init: 0.4,
    },
    heat_pump: {
      max_th_kw: 380,
      cop_nominal: 4.0,
      use_ambient_cop: true,
      ref_outdoor_temp_c: 7.0,
      supply_temp_c: 45.0,
    },
    aux_boiler: {
      eta_boiler: 0.95,
      max_th_kw: 3000,
    },
    co2: {
      pure_co2_eur_per_kg: 0.28,
    },
  }
}
