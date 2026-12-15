import { apiFetch } from '@/lib/api/core'

export interface HydratedEnvironmentInfo {
  environment_id: number
  environment_name: string
  country: string
  applied_fields: Record<string, unknown>
  notes: string[]
}

// ─── 1. Agrivoltaics Co-Optimization ────────────────────────────────────────

export type AgrivoltaicsCropType =
  | 'lettuce'
  | 'berries'
  | 'potato'
  | 'wheat'
  | 'maize'
  | 'custom'

export interface AgrivoltaicsRequest {
  environment_id?: number | null
  epex_price_eur_per_mwh: number[]
  dt_hours?: number
  solar_elevation_deg?: number[]
  solar_azimuth_deg?: number[]
  latitude_deg?: number
  start_day_of_year?: number
  start_solar_hour?: number
  dni_w_m2?: number[]
  dhi_w_m2?: number[]
  ghi_w_m2?: number[]
  ambient_temp_c?: number | number[]
  wind_speed_m_s?: number | number[]
  collector_width_m?: number
  row_pitch_m?: number
  gcr?: number
  hub_height_m?: number
  axis_azimuth_deg?: number
  max_tilt_deg?: number
  albedo?: number
  bifaciality?: number
  dc_capacity_kw?: number
  inverter_ac_kw?: number
  crop_type?: AgrivoltaicsCropType
  land_area_ha?: number
  fixed_tilt_deg?: number
  allow_negative_price_curtailment?: boolean
  tilt_step_deg?: number
  include_timeseries?: boolean
}

export interface AgrivoltaicsStrategySummary {
  strategy: string
  pv_energy_kwh: number
  pv_revenue_eur: number
  pv_negative_price_revenue_eur: number
  bifacial_gain_ratio: number
  mean_row_self_shading_fraction: number
  pv_yield_ratio: number
  crop_yield_ratio: number
  crop_revenue_eur: number
  water_saved_m3: number
  water_savings_eur: number
  din_spec_91434_compliant: boolean
  din_noncompliance_penalty_eur: number
  land_equivalent_ratio: number
  ler_compliant: boolean
  mean_dli_mol_m2_day: number
  par_transmission_ratio: number
  total_value_eur: number
  feathered_negative_price_steps: number
  tracker_angles_deg?: number[]
  p_ac_kw?: number[]
  ground_irradiance_w_m2?: number[]
}

export interface AgrivoltaicsResponse {
  horizon: {
    num_steps: number
    num_days: number
    dt_hours: number
    horizon_hours: number
    horizon_fraction: number
    negative_price_steps: number
    negative_price_hours: number
  }
  reference: {
    pv_reference_gcr: number
    pv_reference_capacity_kw: number
    pv_reference_energy_kwh: number
    open_field_mean_dli_mol_m2_day: number
    open_field_crop_revenue_eur: number
  }
  strategies: {
    fixed_tilt_baseline: AgrivoltaicsStrategySummary
    pv_only_tracking: AgrivoltaicsStrategySummary
    crop_aware_co_optimized: AgrivoltaicsStrategySummary
  }
  comparison: {
    co_optimized_total_value_eur: number
    best_baseline_total_value_eur: number
    total_value_gain_vs_fixed_eur: number
    total_value_gain_vs_pv_only_eur: number
    pv_revenue_gain_vs_pv_only_eur: number
    crop_yield_gain_vs_pv_only_ratio: number
    dli_gain_vs_pv_only_mol_m2_day: number
    ler_gain_vs_pv_only: number
    ler_gain_vs_fixed: number
    strict_dominance_over_baselines: boolean
    negative_price_pv_revenue_saved_eur: number
    negative_price_extra_ground_par_kwh_m2: number
    coord_ascent_sweeps_run: number
  }
  hydrated_from_environment: HydratedEnvironmentInfo | null
}

// ─── 2. BIPV Smart Glazing ──────────────────────────────────────────────────

export type GlazingControlMode = 'continuous' | 'discrete'

export interface BipvSmartGlazingRequest {
  environment_id?: number | null
  dni_w_m2: number[]
  dhi_w_m2: number[]
  solar_zenith_deg: number[]
  solar_azimuth_deg: number[]
  outdoor_temp_c: number[]
  wind_speed_m_s?: number | number[]
  dt_hours?: number | number[]
  import_price_eur_per_kwh: number | number[]
  export_price_eur_per_kwh?: number | number[]
  occupancy?: number | number[]
  internal_heat_gain_kw?: number | number[]
  base_electric_load_kw?: number | number[]
  facade_azimuth_deg?: number
  facade_tilt_deg?: number
  bipv_area_m2?: number
  bipv_efficiency_stc?: number
  bipv_rated_kwp?: number
  window_area_m2?: number
  floor_area_m2?: number
  c_thermal_kwh_per_k?: number
  ua_opaque_kw_per_k?: number
  q_cool_max_kw?: number
  q_heat_max_kw?: number
  t_init_c?: number
  t_min_c?: number | number[]
  t_max_c?: number | number[]
  cop_cool?: number | number[]
  cop_heat?: number | number[]
  enforce_glare_limit?: boolean
  glare_penalty_eur_per_klux_h?: number
  glazing_control_mode?: GlazingControlMode
  terminal_mode?: 'free' | 'fixed' | 'bounds'
  grid_carbon_intensity_kg_per_kwh?: number | number[]
  include_timeseries?: boolean
}

export interface BipvSmartGlazingResponse {
  n_steps: number
  total_hours: number
  occupied_hours: number
  glazing_control_mode: string
  terminal_mode: string
  bipv: {
    total_rated_kwp: number
    generation_kwh: number
    annualized_generation_kwh: number
    specific_yield_kwh_per_kwp: number
    self_consumed_kwh: number
    exported_kwh: number
    curtailed_kwh: number
    self_consumption_ratio: number
    self_sufficiency_ratio: number
    energy_balance_error_kwh: number
    primary_max_cell_temp_c: number
    primary_mean_cell_temp_c: number
    primary_poa_kwh_m2: number
    primary_effective_poa_kwh_m2: number
  }
  baseline: {
    thermal_feasible: boolean
    max_comfort_violation_c: number
    cooling_electric_kwh: number
    heating_electric_kwh: number
    lighting_electric_kwh: number
    total_electric_load_kwh: number
    grid_import_kwh: number
    glare_hours: number
    electricity_cost_eur: number
    total_cost_eur: number
    co2_emissions_kg: number
  }
  optimized: {
    max_comfort_violation_c: number
    cooling_electric_kwh: number
    heating_electric_kwh: number
    lighting_electric_kwh: number
    total_electric_load_kwh: number
    grid_import_kwh: number
    grid_export_kwh: number
    glare_hours: number
    glazing_state_hours: Record<string, number>
    electricity_cost_eur: number
    total_cost_eur: number
    co2_emissions_kg: number
  }
  kpis: {
    bipv_generation_kwh: number
    cooling_electric_savings_kwh: number
    heating_electric_savings_kwh: number
    lighting_electric_savings_kwh: number
    grid_import_reduction_kwh: number
    glare_hours_eliminated: number
    glare_reduction_pct: number
    net_electricity_bill_savings_eur: number
    net_electricity_bill_savings_pct: number
    net_total_cost_savings_eur: number
    self_consumption_ratio: number
    self_sufficiency_ratio: number
    co2_reduction_kg: number
    co2_reduction_pct: number
  }
  diagnostics: {
    dp_objective_eur: number
    hull_cost_sum_eur: number
    dispatch_economics_parity_error_eur: number
    max_thermal_balance_error_c: number
    bipv_energy_balance_error_kwh: number
    solver_renormalizations: number
    decoupled_steps: number
  }
  timeseries?: {
    poa_total_w_m2: number[]
    bipv_ac_kw: number[]
    baseline_indoor_temp_c: number[]
    baseline_q_cool_kw: number[]
    baseline_q_heat_kw: number[]
    optimized_indoor_temp_c: number[]
    optimized_q_cool_kw: number[]
    optimized_q_heat_kw: number[]
    optimized_shgc: number[]
    optimized_t_vis: number[]
    optimized_dominant_state: string[]
    optimized_solar_heat_gain_kw: number[]
    optimized_grid_import_kw: number[]
    optimized_grid_export_kw: number[]
    optimized_bipv_self_consumed_kw: number[]
  } | null
  hydrated_from_environment: HydratedEnvironmentInfo | null
}

// ─── 3. SWRO Desalination DR ────────────────────────────────────────────────

export interface SwroMembranePhysicsRequest {
  feed_salinity_g_per_l?: number
  feed_temperature_c?: number
  recovery_ratio?: number
  nominal_permeate_flow_m3_per_h?: number
  erd_efficiency?: number
  n_sec_bands?: number
}

export interface SwroDesalinationRequest {
  environment_id?: number | null
  water_demand_m3: number[]
  electricity_price_eur_per_kwh: number[]
  pv_generation_kw?: number[]
  dt_hours?: number | number[]
  tank_capacity_m3: number
  fire_reserve_m3?: number
  initial_tank_volume_m3?: number
  terminal_volume_min_m3?: number
  terminal_volume_max_m3?: number
  grid_emission_factor_kg_co2_per_kwh?: number | number[]
  chemical_membrane_vom_eur_per_m3?: number
  min_train_flow_fraction?: number
  membrane_physics?: SwroMembranePhysicsRequest
  plant_capex_eur?: number
  tank_capex_eur?: number
  fixed_om_eur_per_year?: number
  discount_rate?: number
  project_lifetime_years?: number
}

export interface SwroLcowBreakdown {
  electricity_eur_per_m3: number
  chemicals_membrane_vom_eur_per_m3: number
  shortfall_eur_per_m3: number
  capex_eur_per_m3: number
  fixed_om_eur_per_m3: number
  total_eur_per_m3: number
}

export interface SwroDispatchSummary {
  n_steps: number
  n_bands: number
  horizon_hours: number
  tank_volume_m3: number[]
  permeate_production_m3: number[]
  unserved_water_m3: number[]
  electricity_kwh: number[]
  grid_import_kwh: number[]
  pv_self_consumed_kwh: number[]
  pv_curtailed_kwh: number[]
  grid_power_kw: number[]
  plant_power_kw: number[]
  total_cost_eur: number
  electricity_cost_eur: number
  vom_cost_eur: number
  shortfall_cost_eur: number
  total_permeate_m3: number
  total_demand_m3: number
  total_unserved_m3: number
  total_electricity_kwh: number
  total_grid_import_kwh: number
  total_pv_available_kwh: number
  total_pv_self_consumed_kwh: number
  pv_self_consumption_pct: number
  average_sec_kwh_per_m3: number
  peak_grid_power_kw: number
  peak_plant_power_kw: number
  total_co2_tco2e: number
  terminal_tank_volume_m3: number
}

export interface SwroMembranePhysicsSummary {
  feed_salinity_g_per_l: number
  feed_temperature_c: number
  recovery_ratio: number
  feed_osmotic_pressure_bar: number
  concentrate_osmotic_pressure_bar: number
  feed_pressure_bar: number
  sec_total_kwh_per_m3: number
  sec_without_erd_kwh_per_m3: number
  erd_energy_savings_kwh_per_m3: number
  erd_energy_savings_pct: number
  thermodynamic_min_sec_kwh_per_m3: number
  second_law_ro_efficiency: number
  permeate_flow_m3_per_h: number
  brine_flow_m3_per_h: number
  brine_salinity_g_per_l: number
  max_brine_salinity_g_per_l: number
  brine_compliant: boolean
}

export interface SwroDesalinationResponse {
  dispatch: SwroDispatchSummary
  baseline: SwroDispatchSummary
  economics: {
    optimized_total_cost_eur: number
    optimized_electricity_cost_eur: number
    baseline_total_cost_eur: number
    baseline_electricity_cost_eur: number
    total_cost_savings_eur: number
    total_cost_savings_pct: number
    electricity_cost_savings_eur: number
    electricity_cost_savings_pct: number
    pv_self_consumption_uplift_kwh: number
    pv_self_consumption_uplift_pct_points: number
    avoided_co2_tco2e: number
    peak_grid_power_reduction_kw: number
    peak_grid_power_reduction_pct: number
    lcow_optimized: SwroLcowBreakdown
    lcow_baseline: SwroLcowBreakdown
    lcow_reduction_eur_per_m3: number
    lcow_reduction_pct: number
  }
  membrane_physics: SwroMembranePhysicsSummary | null
  hydrated_from_environment: HydratedEnvironmentInfo | null
}

// ─── API Client Functions ───────────────────────────────────────────────────

export function evaluateAgrivoltaics(
  token: string,
  payload: AgrivoltaicsRequest,
  signal?: AbortSignal,
): Promise<AgrivoltaicsResponse> {
  return apiFetch<AgrivoltaicsResponse>('/agri-bipv-desalination/agrivoltaics', {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
    signal,
  })
}

export function evaluateBipvSmartGlazing(
  token: string,
  payload: BipvSmartGlazingRequest,
  signal?: AbortSignal,
): Promise<BipvSmartGlazingResponse> {
  return apiFetch<BipvSmartGlazingResponse>(
    '/agri-bipv-desalination/bipv-smart-glazing',
    {
      method: 'POST',
      token,
      body: JSON.stringify(payload),
      signal,
    },
  )
}

export function evaluateSwroDesalination(
  token: string,
  payload: SwroDesalinationRequest,
  signal?: AbortSignal,
): Promise<SwroDesalinationResponse> {
  return apiFetch<SwroDesalinationResponse>(
    '/agri-bipv-desalination/swro-desalination',
    {
      method: 'POST',
      token,
      body: JSON.stringify(payload),
      signal,
    },
  )
}

// ─── Verified Sample Scenario Presets (Labelled) ────────────────────────────

export function buildAgrivoltaicsPreset(
  overrides: Partial<AgrivoltaicsRequest> = {},
): AgrivoltaicsRequest {
  const n = 48
  const epex: number[] = []
  const ghi: number[] = []
  const temp: number[] = []

  for (let t = 0; t < n; t += 1) {
    const h = t % 24
    const g =
      h >= 6 && h <= 20
        ? Math.max(0, Math.round(880 * Math.sin((Math.PI * (h - 5.5)) / 15) * 10) / 10)
        : 0
    ghi.push(g)
    const tc =
      h >= 5 && h <= 23
        ? Math.round((16 + 10 * Math.sin((Math.PI * (h - 5)) / 18)) * 10) / 10
        : 15
    temp.push(tc)
    if (h >= 11 && h <= 14) {
      epex.push(t < 24 ? -35 : -45)
    } else if (h >= 18 && h <= 21) {
      epex.push(145)
    } else if (h >= 7 && h <= 10) {
      epex.push(82)
    } else {
      epex.push(48)
    }
  }

  return {
    epex_price_eur_per_mwh: epex,
    ghi_w_m2: ghi,
    latitude_deg: 51.44,
    start_day_of_year: 172,
    start_solar_hour: 0,
    dt_hours: 1.0,
    ambient_temp_c: temp,
    wind_speed_m_s: 2.8,
    crop_type: 'berries',
    land_area_ha: 2.5,
    dc_capacity_kw: 850,
    collector_width_m: 2.4,
    row_pitch_m: 6.5,
    hub_height_m: 3.2,
    max_tilt_deg: 55,
    albedo: 0.28,
    bifaciality: 0.78,
    fixed_tilt_deg: 25,
    tilt_step_deg: 5,
    allow_negative_price_curtailment: false,
    include_timeseries: true,
    ...overrides,
  }
}

// Deterministic summer solstice (DOY 172, 51.44°N) hourly solar geometry (zenith = 90 - elevation)
const BIPV_SUMMER_ZENITH_DEG: readonly number[] = [
  104.82, 102.54, 98.19, 92.12, 84.7, 76.32, 67.35, 58.13, 49.02, 40.44, 32.91, 28.58,
  28.58, 32.91, 40.44, 49.02, 58.13, 67.35, 76.32, 84.7, 92.12, 98.19, 102.54, 104.82,
]

const BIPV_SUMMER_AZIMUTH_DEG: readonly number[] = [
  7.12, 21.08, 34.35, 46.75, 58.34, 69.41, 80.38, 91.77, 104.35, 119.56, 139.75, 165.5,
  194.5, 220.25, 240.44, 255.65, 268.23, 279.62, 290.59, 301.66, 313.25, 325.65, 338.92, 352.88,
]

export function buildBipvSmartGlazingPreset(
  overrides: Partial<BipvSmartGlazingRequest> = {},
): BipvSmartGlazingRequest {
  const dni: number[] = []
  const dhi: number[] = []
  const outTemp: number[] = []
  const occ: number[] = []
  const importPrices: number[] = []
  const exportPrices: number[] = []
  const baseElectric: number[] = []
  const internalGain: number[] = []

  for (let h = 0; h < 24; h += 1) {
    const alt = 90 - BIPV_SUMMER_ZENITH_DEG[h]
    if (alt > 2) {
      const s = Math.sin((alt * Math.PI) / 180)
      dni.push(Math.round(780 * Math.pow(s, 0.45) * 10) / 10)
      dhi.push(Math.round((115 * s + 25) * 10) / 10)
    } else {
      dni.push(0)
      dhi.push(0)
    }
    outTemp.push(
      h >= 5 && h <= 23
        ? Math.round((19 + 11.5 * Math.sin((Math.PI * (h - 5)) / 18)) * 10) / 10
        : 18,
    )
    const occupied = h >= 8 && h <= 18
    occ.push(occupied ? 1 : 0)
    const pImp = h >= 13 && h <= 20 ? 0.34 : h >= 8 && h <= 12 ? 0.24 : 0.14
    importPrices.push(pImp)
    exportPrices.push(Math.round(pImp * 0.35 * 1000) / 1000)
    baseElectric.push(occupied ? 18 : 6)
    internalGain.push(occupied ? 14 : 2.5)
  }

  return {
    dni_w_m2: dni,
    dhi_w_m2: dhi,
    solar_zenith_deg: [...BIPV_SUMMER_ZENITH_DEG],
    solar_azimuth_deg: [...BIPV_SUMMER_AZIMUTH_DEG],
    outdoor_temp_c: outTemp,
    wind_speed_m_s: 2.5,
    dt_hours: 1.0,
    import_price_eur_per_kwh: importPrices,
    export_price_eur_per_kwh: exportPrices,
    occupancy: occ,
    internal_heat_gain_kw: internalGain,
    base_electric_load_kw: baseElectric,
    facade_azimuth_deg: 205,
    facade_tilt_deg: 90,
    bipv_area_m2: 220,
    bipv_efficiency_stc: 0.175,
    window_area_m2: 140,
    floor_area_m2: 900,
    c_thermal_kwh_per_k: 45,
    ua_opaque_kw_per_k: 0.85,
    q_cool_max_kw: 75,
    q_heat_max_kw: 55,
    t_init_c: 22,
    t_min_c: 20.5,
    t_max_c: 24.5,
    cop_cool: 3.4,
    cop_heat: 3.2,
    enforce_glare_limit: true,
    glare_penalty_eur_per_klux_h: 0.4,
    glazing_control_mode: 'continuous',
    terminal_mode: 'free',
    grid_carbon_intensity_kg_per_kwh: 0.28,
    include_timeseries: true,
    ...overrides,
  }
}

export function buildSwroDesalinationPreset(
  overrides: Partial<SwroDesalinationRequest> = {},
): SwroDesalinationRequest {
  const base: SwroDesalinationRequest = {
    water_demand_m3: [
      220, 200, 190, 195, 210, 260, 340, 410, 440, 430, 410, 395,
      385, 375, 380, 400, 440, 480, 510, 470, 410, 350, 290, 240,
    ],
    electricity_price_eur_per_kwh: [
      0.07, 0.06, 0.055, 0.055, 0.065, 0.09, 0.15, 0.19, 0.21, 0.17, 0.12, 0.08,
      0.06, 0.06, 0.09, 0.16, 0.24, 0.32, 0.36, 0.33, 0.25, 0.18, 0.12, 0.08,
    ],
    pv_generation_kw: [
      0, 0, 0, 0, 0, 30, 180, 420, 720, 980, 1180, 1300,
      1340, 1280, 1120, 860, 540, 240, 60, 0, 0, 0, 0, 0,
    ],
    dt_hours: 1.0,
    tank_capacity_m3: 3600,
    fire_reserve_m3: 600,
    initial_tank_volume_m3: 1800,
    terminal_volume_min_m3: 1800,
    terminal_volume_max_m3: 3600,
    grid_emission_factor_kg_co2_per_kwh: 0.28,
    chemical_membrane_vom_eur_per_m3: 0.12,
    min_train_flow_fraction: 0.15,
    membrane_physics: {
      feed_salinity_g_per_l: 35,
      feed_temperature_c: 22,
      recovery_ratio: 0.45,
      nominal_permeate_flow_m3_per_h: 650,
      erd_efficiency: 0.96,
      n_sec_bands: 3,
    },
    plant_capex_eur: 8_500_000,
    tank_capex_eur: 950_000,
    fixed_om_eur_per_year: 320_000,
    discount_rate: 0.06,
    project_lifetime_years: 20,
  }

  return {
    ...base,
    ...overrides,
    membrane_physics: {
      ...base.membrane_physics,
      ...(overrides.membrane_physics ?? {}),
    },
  }
}
