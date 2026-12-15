import type {
  AtesSeasonalRequest,
  BivalentHybridHpRequest,
  ChpSystemRequest,
  StratifiedTesRequest,
} from '@/lib/api/thermal-systems'

export const SAMPLE_SCENARIO_BADGE = 'Sample scenario (labelled)'

export const CHP_SAMPLE_LABEL =
  'Sample scenario (labelled) — Chalmers 9 MWth / 4.5 MWe Campus CHP (24h Winter)'

export const HYBRID_HP_SAMPLE_LABEL =
  'Sample scenario (labelled) — Dutch NEN 7120 Hybrid Row-House Cold Snap (24h)'

export const STRATIFIED_TES_SAMPLE_LABEL =
  'Sample scenario (labelled) — 500 L 8-Node Stratified Buffer Tank + Legionella Cycle (48h)'

export const ATES_SAMPLE_LABEL =
  'Sample scenario (labelled) — Eindhoven Campus WKO 12-Month Seasonal Cycle (BRL 6000-21)'

export const CHP_SAMPLE_PRESET: ChpSystemRequest = {
  heat_demand_kw: [
    5800, 5900, 6100, 6300, 6800, 7400,
    8200, 8800, 9000, 8600, 8100, 7600,
    7300, 7200, 7400, 7900, 8500, 8900,
    8700, 8200, 7600, 7000, 6500, 6000,
  ],
  elec_demand_kw: [
    2600, 2500, 2450, 2500, 2700, 3100,
    3700, 4200, 4500, 4400, 4300, 4200,
    4100, 4150, 4250, 4400, 4600, 4700,
    4500, 4100, 3700, 3300, 2900, 2700,
  ],
  elec_price_eur_per_kwh: [
    0.05, 0.045, 0.04, 0.045, 0.06, 0.08,
    0.12, 0.16, 0.18, 0.15, 0.13, 0.12,
    0.11, 0.11, 0.12, 0.14, 0.19, 0.22,
    0.20, 0.16, 0.12, 0.09, 0.07, 0.055,
  ],
  fuel_price_eur_per_kwh: 0.045,
  carbon_price_eur_per_ton: 65.0,
  dt_hours: 1.0,
  chp_type: 'back_pressure',
  dispatch_mode: 'spark_spread',
  p_rated_kw: 4500.0,
  eta_e_rated: 0.36,
  eta_th_rated: 0.52,
  min_load_fraction: 0.4,
  eta_boiler: 0.9,
  compare_modes: true,
  include_timeseries: true,
}

export const HYBRID_HP_SAMPLE_PRESET: BivalentHybridHpRequest = {
  outdoor_temp_c: [
    -4.0, -4.5, -5.0, -5.5, -5.0, -4.0,
    -2.5, -1.0, 0.5, 1.5, 2.5, 3.0,
    3.5, 3.0, 2.0, 1.0, -0.5, -1.5,
    -2.0, -2.5, -3.0, -3.5, -3.8, -4.0,
  ],
  heat_demand_kw: [
    5.5, 5.6, 5.8, 6.0, 6.4, 7.2,
    8.5, 9.2, 8.0, 6.8, 6.0, 5.5,
    5.2, 5.4, 5.8, 6.6, 7.8, 8.8,
    8.4, 7.6, 6.8, 6.2, 5.8, 5.6,
  ],
  hp_rated_thermal_kw: 6.0,
  boiler_rated_thermal_kw: 24.0,
  elec_import_price_eur_per_kwh: [
    0.18, 0.17, 0.16, 0.16, 0.18, 0.22,
    0.28, 0.34, 0.30, 0.24, 0.20, 0.18,
    0.15, 0.14, 0.17, 0.23, 0.35, 0.42,
    0.39, 0.32, 0.26, 0.22, 0.20, 0.19,
  ],
  gas_price_eur_per_kwh: 0.11,
  step_hours: 1.0,
  pv_kw: [
    0.0, 0.0, 0.0, 0.0, 0.0, 0.0,
    0.0, 0.2, 0.8, 1.6, 2.2, 2.6,
    2.8, 2.4, 1.7, 0.9, 0.2, 0.0,
    0.0, 0.0, 0.0, 0.0, 0.0, 0.0,
  ],
  carbon_price_eur_per_ton: 60.0,
  include_timeseries: true,
}

const TES_DAY_LOAD = [
  0.5, 0.4, 0.4, 0.4, 0.5, 1.0,
  2.6, 3.4, 2.2, 1.2, 0.9, 1.0,
  1.4, 1.1, 0.8, 0.9, 1.5, 2.5,
  3.2, 2.8, 2.0, 1.4, 0.9, 0.6,
]

export const STRATIFIED_TES_SAMPLE_PRESET: StratifiedTesRequest = {
  q_discharge_kw: [...TES_DAY_LOAD, ...TES_DAY_LOAD],
  num_nodes: 8,
  volume_l: 500.0,
  height_to_diameter_ratio: 2.5,
  u_loss_w_m2_k: 0.45,
  dt_hours: 1.0,
  t_source_c: 7.0,
  eta_lorentz: 0.48,
  p_hp_elec_max_kw: 4.0,
  t_charge_target_c: 55.0,
  t_charge_trigger_c: 48.0,
  p_aux_max_kw: 6.0,
  pasteurization_enabled: true,
  pasteurization_interval_hours: 24.0,
  pasteurization_temp_c: 62.0,
  pasteurization_hold_hours: 1.0,
  pasteurization_scope: 'all',
}

export const ATES_SAMPLE_PRESET: AtesSeasonalRequest = {
  heating_demand_kw: [
    420, 380, 290, 170, 65, 15,
    5, 5, 45, 165, 295, 400,
  ],
  cooling_demand_kw: [
    10, 10, 25, 55, 120, 210,
    260, 245, 130, 45, 15, 10,
  ],
  ambient_temp_c: [
    2.5, 3.2, 6.2, 9.8, 14.0, 18.5,
    20.2, 19.8, 15.4, 11.0, 6.5, 3.5,
  ],
  step_hours: 730.0,
  pv_kw: [
    25, 45, 85, 130, 165, 185,
    180, 160, 115, 70, 35, 20,
  ],
  electricity_import_price_eur_per_kwh: 0.22,
  electricity_export_price_eur_per_kwh: 0.07,
  t_warm_c: 16.0,
  t_cold_c: 8.0,
  hp_max_th_kw: 500.0,
  t_heating_supply_c: 45.0,
  free_cooling_max_th_kw: 500.0,
  max_imbalance_ratio: 0.15,
  regeneration_enabled: true,
  regen_max_th_kw: 350.0,
  include_timeseries: true,
}

export const MONTH_LABELS = [
  'Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun',
  'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec',
] as const
