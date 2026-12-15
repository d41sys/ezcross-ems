import { apiFetch } from '@/lib/api/core'

export interface EnvironmentHydrationMetadata {
  environment_id: number
  environment_name: string
  country: string
  solar_pv_kw: number
  solar_pv_mw: number
  battery_power_kw: number
  battery_power_mw: number
  battery_energy_kwh: number
  battery_energy_mwh: number
  transformer_capacity_kw: number | null
  transformer_capacity_mw: number | null
  pv_asset_count: number
  battery_asset_count: number
  lec_count: number
  applied_fields: string[]
}

// ─── 1. ENTSO-E ERAA Resource Adequacy & Portfolio ELCC Synergy ──────────────

export interface ThermalUnitInput {
  capacity_mw: number
  forced_outage_rate: number
  name?: string | null
}

export interface AdequacyBessInput {
  power_mw: number
  energy_mwh?: number | null
  duration_hours?: number | null
  charge_efficiency?: number
  discharge_efficiency?: number
  initial_soc_fraction?: number
}

export interface ElccSynergyRequest {
  environment_id?: number | null
  load_mw: number[]
  units: ThermalUnitInput[]
  pv_profile_mw?: number[] | null
  pv_nameplate_mw?: number | null
  wind_profile_mw?: number[] | null
  wind_nameplate_mw?: number | null
  bess?: AdequacyBessInput | null
  step_hours?: number
  metric?: 'lole' | 'eens'
  dispatch_mode?: 'optimal' | 'greedy'
  country_code?: 'NL' | 'BE' | 'FR' | 'DE' | 'SE' | 'CUSTOM' | null
  reliability_standard_lole_hours?: number | null
  target_lole_hours?: number | null
  voll_eur_per_mwh?: number
}

export interface AdequacySummary {
  horizon_steps: number
  step_hours: number
  horizon_hours: number
  lole_hours: number
  annualized_lole_hours: number
  eens_mwh: number
  eue_mwh: number
  annualized_eens_mwh: number
  lolp_peak: number
  max_lolp: number
  peak_gross_load_mw: number
  peak_net_load_mw: number
  total_installed_capacity_mw: number
  expected_available_capacity_mw: number
  reserve_margin_pct: number | null
  voll_eur_per_mwh: number
  voll_risk_cost_eur: number
  country_code: string
  reliability_standard_lole_hours: number
  lole_margin_hours: number
  is_compliant: boolean
  step_lolp?: number[]
  net_load_mw?: number[]
}

export interface ElccSynergyResponse {
  metric: string
  standalone_elcc_mw: Record<string, number>
  standalone_elcc_pct: Record<string, number>
  standalone_nameplate_mw: Record<string, number>
  sum_standalone_elcc_mw: number
  portfolio_elcc_mw: number
  portfolio_nameplate_mw: number
  portfolio_elcc_pct: number
  synergy_bonus_mw: number
  synergy_bonus_pct_of_standalone: number
  synergy_bonus_pct_of_nameplate: number
  baseline_adequacy: AdequacySummary
  portfolio_adequacy: AdequacySummary
  lole_reduction_hours: number
  eens_reduction_mwh: number
  voll_risk_cost_savings_eur: number
  hydrated_from_environment: EnvironmentHydrationMetadata | null
}

// ─── 2. Multi-Week Dunkelflaute LDES Dispatch vs 4h BESS Benchmark ───────────

export type LdesTechnology = 'phs' | 'acaes' | 'flow' | 'gravity'

export interface LdesDunkelflauteRequest {
  environment_id?: number | null
  technology: LdesTechnology
  prices_eur_per_mwh: number[]
  net_load_mw?: number[] | null
  grid_import_limit_mw?: number | null
  voll_eur_per_mwh?: number
  dt_hours?: number
  p_charge_max_mw: number
  p_discharge_max_mw: number
  initial_soc_fraction?: number
  min_soc_fraction?: number
  max_soc_fraction?: number
  enforce_terminal_soc?: boolean
  compare_4h_bess?: boolean
  include_timeseries?: boolean
  volume_max_m3?: number | null
  head_min_m?: number | null
  head_max_m?: number | null
  eta_pump?: number | null
  eta_turbine?: number | null
  inflow_m3_per_h?: number | null
  cavern_volume_m3?: number | null
  p_min_bar?: number | null
  p_max_bar?: number | null
  p_ambient_bar?: number | null
  eta_compressor?: number | null
  eta_expander?: number | null
  eta_tes?: number | null
  energy_capacity_mwh?: number | null
  duration_h?: number | null
  eta_charge?: number | null
  eta_discharge?: number | null
  self_discharge_rate_per_h?: number | null
  vom_eur_per_kwh?: number | null
}

export interface Bess4hBenchmark {
  duration_h: number
  energy_capacity_mwh: number
  eta_charge: number
  eta_discharge: number
  total_cost_eur: number
  unserved_mwh: number
  unserved_mwh_avoided: number
  cost_savings_vs_no_storage_eur: number
  charged_mwh: number
  discharged_mwh: number
  realized_rte: number | null
  equivalent_full_cycles: number
  terminal_soc_mwh: number
}

export interface LdesDunkelflauteResponse {
  technology: string
  physics: Record<string, unknown>
  horizon_steps: number
  dt_hours: number
  horizon_hours: number
  enforce_terminal_soc: boolean
  initial_soc_mwh: number
  terminal_soc_mwh: number
  min_soc_mwh: number
  max_soc_mwh: number
  charged_mwh: number
  discharged_mwh: number
  self_discharge_loss_mwh: number
  inflow_mwh: number
  inflow_kept_mwh: number
  spill_mwh: number
  realized_rte: number | null
  equivalent_full_cycles: number
  no_storage_cost_eur: number
  no_storage_unserved_mwh: number
  ldes_dispatch_cost_eur: number
  ldes_energy_cost_eur: number
  ldes_unserved_cost_eur: number
  ldes_vom_cost_eur: number
  ldes_standby_cost_eur: number
  ldes_total_cost_eur: number
  ldes_arbitrage_revenue_eur: number
  ldes_unserved_mwh: number
  dunkelflaute_unserved_mwh_avoided: number
  cost_savings_vs_no_storage_eur: number
  cost_savings_vs_4h_bess_eur: number | null
  unserved_reduction_vs_4h_bess_mwh: number | null
  bess_4h_benchmark: Bess4hBenchmark | null
  lcos_eur_per_mwh: number | null
  lcos_ex_charging_eur_per_mwh: number | null
  annualized_discharged_mwh: number
  max_step_energy_balance_error_mwh: number
  global_energy_balance_error_mwh: number
  max_head_volume_energy_error_mwh: number | null
  max_cavern_exergy_error_mwh: number | null
  timeseries: Record<string, number[]> | null
  hydrated_from_environment: EnvironmentHydrationMetadata | null
}

// ─── 3. IEC 61400 Wind Turbine & Farm Yield ──────────────────────────────────

export interface WindShearInput {
  method?: 'power_law' | 'log_law'
  reference_height_m: number
  hub_height_m: number
  shear_exponent?: number | null
  roughness_length_m?: number | null
}

export interface WindAirDensityInput {
  regulation_type?: 'pitch_regulated' | 'stall_regulated'
  temperature_c?: number | null
  altitude_m?: number | null
  pressure_pa?: number | null
  air_density_kg_m3?: number | null
  reference_density_kg_m3?: number
}

export interface WindJensenWakeInput {
  thrust_coefficient_ct: number
  downwind_distances_m: number[]
  terrain?: 'onshore' | 'offshore'
  wake_decay_k?: number | null
  rotor_diameter_m?: number | null
}

export interface WindIec61400Request {
  environment_id?: number | null
  wind_speeds_m_s: number[]
  power_curve: [number, number][]
  timestep_hours?: number
  turbine_count?: number
  rated_power_kw?: number | null
  cut_in_speed_m_s?: number | null
  cut_out_speed_m_s?: number | null
  rotor_diameter_m?: number | null
  shear?: WindShearInput | null
  air_density?: WindAirDensityInput | null
  jensen_wake?: WindJensenWakeInput | null
  wake_loss_factor?: number | null
  curtailment_limit_kw?: number | null
  curtailment_limits_kw?: number[] | null
  include_timeseries?: boolean
}

export interface WindIec61400Response {
  step_count: number
  timestep_hours: number
  total_hours: number
  turbine_count: number
  rated_power_kw: number
  farm_rated_power_kw: number
  mean_wind_speed_m_s: number
  air_density_kg_m3: number
  regulation_type: string
  jensen_velocity_deficit: number
  wake_loss_factor: number
  gross_energy_kwh: number
  wake_loss_kwh: number
  curtailed_energy_kwh: number
  net_energy_kwh: number
  max_net_power_kw: number
  capacity_factor_pct: number
  gross_capacity_factor_pct: number
  full_load_hours: number
  betz_limit: number
  rotor_swept_area_m2: number | null
  betz_compliant: boolean | null
  max_cp_observed: number | null
  betz_violations: Record<string, number>[]
  reconciliation_error_kwh: number
  all_reconciled: boolean
  gross_power_kw_series: number[] | null
  net_power_kw_series: number[] | null
  curtailed_power_kw_series: number[] | null
  effective_wind_speeds_m_s: number[] | null
  hydrated_from_environment: EnvironmentHydrationMetadata | null
}

// ─── 4. IEC 62351 / ISO 15118-20 DER Telemetry Integrity ────────────────────

export interface TelemetryIntegrityRequest {
  environment_id?: number | null
  p_grid_kw: number[]
  p_load_kw: number[]
  p_pv_kw?: number[] | null
  p_bess_ch_kw?: number[] | null
  p_bess_dis_kw?: number[] | null
  p_ev_ch_kw?: number[] | null
  p_ev_v2g_kw?: number[] | null
  e_bess_kwh?: number[] | null
  e_bess_init_kwh?: number | null
  timestamps_s?: number[] | null
  dt_hours?: number
  sigma_kcl_kw?: number
  sigma_soc_kwh?: number
  eta_ch?: number
  eta_dis?: number
  p_pv_max_kw?: number | null
  p_bess_ch_max_kw?: number | null
  p_bess_dis_max_kw?: number | null
  p_grid_max_kw?: number | null
  soc_min_kwh?: number | null
  soc_max_kwh?: number | null
  alpha?: number
  k_slack?: number
  h_threshold?: number
  cusum_reset_on_alarm?: boolean
  ground_truth_anomaly_mask?: boolean[] | null
}

export interface TelemetryStatisticalOutput {
  alpha: number
  df: number
  chi2_critical: number
  chi2_stats: number[]
  chi2_alarms: boolean[]
  chi2_alarm_count: number
  cusum_pos: Record<string, number[]>
  cusum_neg: Record<string, number[]>
  cusum_alarms: boolean[]
  cusum_alarm_count: number
  h_threshold: number
}

export interface TelemetryIntegrityResponse {
  n_steps: number
  residuals: Record<string, unknown>
  statistical: TelemetryStatisticalOutput
  anomaly_mask: boolean[]
  anomaly_count: number
  anomaly_rate: number
  dominant_fault_per_step: string[]
  active_faults_per_step: string[][]
  fault_counts: Record<string, number>
  dominant_fault_overall: string
  benchmark_metrics: Record<string, number | null> | null
  reconstructed_p_grid: number[]
  reconstructed_e_bess: number[] | null
  reconstruction: Record<string, unknown>
  hydrated_from_environment: EnvironmentHydrationMetadata | null
}

// ─── API Client Functions ────────────────────────────────────────────────────

export function computeElccSynergy(
  token: string,
  payload: ElccSynergyRequest,
  signal?: AbortSignal,
): Promise<ElccSynergyResponse> {
  return apiFetch<ElccSynergyResponse>('/system-adequacy/elcc-synergy', {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
    signal,
  })
}

export function computeLdesDunkelflaute(
  token: string,
  payload: LdesDunkelflauteRequest,
  signal?: AbortSignal,
): Promise<LdesDunkelflauteResponse> {
  return apiFetch<LdesDunkelflauteResponse>('/system-adequacy/ldes-dunkelflaute', {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
    signal,
  })
}

export function computeWindIec61400(
  token: string,
  payload: WindIec61400Request,
  signal?: AbortSignal,
): Promise<WindIec61400Response> {
  return apiFetch<WindIec61400Response>('/system-adequacy/wind-iec61400', {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
    signal,
  })
}

export function computeTelemetryIntegrity(
  token: string,
  payload: TelemetryIntegrityRequest,
  signal?: AbortSignal,
): Promise<TelemetryIntegrityResponse> {
  return apiFetch<TelemetryIntegrityResponse>('/system-adequacy/telemetry-integrity', {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
    signal,
  })
}
