import { apiFetch } from '@/lib/api/core'

export interface EnvironmentHydrationMetadata {
  environment_id: number
  environment_name: string
  country: string
  hydrated_fields: string[]
  battery_count: number
  total_battery_power_kw: number | null
  total_battery_energy_kwh: number | null
  transformer_capacity_kw: number | null
  notes: string[]
}

// ─── 1. Two-Stage Stochastic CVaR / VSS / EVPI Dispatch ─────────────────────

export interface StochasticBatteryConfig {
  capacity_kwh?: number
  max_charge_kw?: number | null
  max_discharge_kw?: number | null
  max_power_kw?: number | null
  charge_efficiency?: number
  discharge_efficiency?: number
  soc_min_fraction?: number
  soc_max_fraction?: number
  initial_soc_fraction?: number
  self_discharge_rate_per_hour?: number
  terminal_soc_mode?: 'free' | 'at_least_initial' | 'equal_initial'
  degradation_eur_per_kwh?: number
}

export interface StochasticScenarioInput {
  scenario_id: string
  probability: number
  demand_kw: number[]
  pv_kw?: number[] | null
  da_import_price_eur_per_kwh?: number[] | null
  da_export_price_eur_per_kwh?: number[] | null
  imb_deficit_price_eur_per_kwh?: number[] | null
  imb_surplus_price_eur_per_kwh?: number[] | null
}

export interface StochasticCvarRequest {
  environment_id?: number | null
  dt_hours?: number
  grid_import_limit_kw?: number | null
  grid_export_limit_kw?: number | null
  battery?: StochasticBatteryConfig | null
  da_import_price_eur_per_kwh?: number[] | null
  da_export_price_eur_per_kwh?: number[] | null
  imb_deficit_price_eur_per_kwh?: number[] | null
  imb_surplus_price_eur_per_kwh?: number[] | null
  scenarios: StochasticScenarioInput[]
  risk_aversion?: number
  cvar_alpha?: number
  allow_pv_curtailment?: boolean
  pv_curtailment_cost_eur_per_kwh?: number
  allow_load_shedding?: boolean
  voll_eur_per_kwh?: number
  demand_charge_eur_per_kw?: number
  cost_budget_eur?: number | null
  peak_threshold_kw?: number | null
  include_pareto_frontier?: boolean
  pareto_lambdas?: number[] | null
}

export interface StochasticFirstStageSchedule {
  da_buy_kw: number[]
  da_sell_kw: number[]
  da_net_kw: number[]
  da_buy_kwh?: number
  da_sell_kwh?: number
}

export interface StochasticScenarioDispatch {
  scenario_id: string
  probability: number
  total_cost_eur: number
  da_cost_eur: number
  imbalance_cost_eur: number
  degradation_cost_eur: number
  demand_charge_eur: number
  peak_import_kw: number
  imbalance_up_kwh: number
  imbalance_dn_kwh: number
  load_shed_kwh: number
  pv_curtail_kwh: number
  battery_charge_kw: number[]
  battery_discharge_kw: number[]
  soc_kwh: number[]
}

export interface StochasticDispatchSolution {
  status: string
  horizon_steps: number
  dt_hours: number
  scenario_count: number
  risk_aversion: number
  cvar_alpha: number
  objective_eur: number
  expected_cost_eur: number
  var_eur: number
  cvar_eur: number
  worst_case_cost_eur: number
  best_case_cost_eur: number
  cost_std_eur: number
  first_stage: StochasticFirstStageSchedule
  scenarios: StochasticScenarioDispatch[]
  tail_diagnostics: {
    var_eur: number
    cvar_eur: number
    load_shedding_prob: number
    expected_load_shedding_kwh: number
    expected_pv_curtailment_kwh: number
    expected_imbalance_up_kwh: number
    expected_imbalance_dn_kwh: number
  }
}

export interface StochasticValueMetrics {
  ws_expected_cost_eur: number
  rp_neutral_expected_cost_eur: number
  eev_expected_cost_eur: number
  eev_cvar_eur: number
  ev_deterministic_cost_eur: number
  evpi_eur: number
  vss_eur: number
  evpi_pct_of_rp: number
  vss_pct_of_eev: number
}

export interface StochasticRiskComparison {
  risk_aversion: number
  cvar_alpha: number
  rp_expected_cost_eur: number
  rp_cvar_eur: number
  rp_neutral_expected_cost_eur: number
  rp_neutral_cvar_eur: number
  expected_cost_premium_eur: number
  cvar_reduction_eur: number
}

export interface StochasticParetoPoint {
  risk_aversion: number
  objective_eur: number
  expected_cost_eur: number
  var_eur: number
  cvar_eur: number
  worst_case_cost_eur: number
  expected_cost_premium_eur: number
  cvar_reduction_eur: number
  da_net_kw: number[]
}

export interface StochasticParetoFrontier {
  status: string
  cvar_alpha: number
  points: StochasticParetoPoint[]
  is_expected_cost_monotone: boolean
  is_cvar_monotone: boolean
  max_cvar_reduction_eur: number
  max_expected_cost_premium_eur: number
}

export interface StochasticWsScenario {
  scenario_id: string
  probability: number
  perfect_info_cost_eur: number
  da_net_kw: number[]
}

export interface StochasticEevScenario {
  scenario_id: string
  probability: number
  total_cost_eur: number
}

export interface StochasticCvarResponse {
  status: string
  dispatch: StochasticDispatchSolution
  rp_neutral: StochasticDispatchSolution
  stochastic_value: StochasticValueMetrics
  risk_comparison: StochasticRiskComparison
  ev_first_stage: StochasticFirstStageSchedule
  ws_scenarios: StochasticWsScenario[]
  eev_scenarios: StochasticEevScenario[]
  pareto_frontier: StochasticParetoFrontier | null
  hydrated_from_environment: EnvironmentHydrationMetadata | null
}

// ─── 2. Grid-Forming BESS & ENTSO-E RfG 2.0 Stability ───────────────────────

export interface FrequencyEventInput {
  delta_p_mw: number
  f_nom_hz?: number
  s_sys_mva?: number
  h_sys_s?: number
  d_sys_pu?: number
  k_gov_pu?: number
  t_gov_s?: number
  d_vsm_pu?: number
  d_gfl_pu?: number | null
  i_max_pu?: number
  p_pre_mw?: number
  q_pre_mvar?: number
  t_delay_gfl_s?: number
  t_ramp_gfl_s?: number
  dt_s?: number
  duration_s?: number
  rocof_window_s?: number
  rocof_limit_hz_per_s?: number
  f_nadir_min_hz?: number
  f_zenith_max_hz?: number
  include_timeseries?: boolean
}

export interface ColocatedIbrInput {
  p_mw: number
  interaction_factor?: number
}

export interface WeakGridInput {
  s_sc_mva: number
  v_poc_kv?: number
  x_over_r_ratio?: number
  i_max_pu?: number
  colocated_ibrs?: ColocatedIbrInput[]
  scr_weak_threshold?: number
  escr_critical_threshold?: number
  escr_target?: number
  h_vsm_target_s?: number
  delta_p_ref_mw?: number | null
}

export interface GridFormingBessRequest {
  environment_id?: number | null
  prices_eur_per_mwh: number[]
  dt_hours?: number
  p_rated_mw?: number | null
  e_capacity_mwh?: number | null
  s_inv_mva?: number | null
  h_vsm_s?: number
  eta_charge?: number
  eta_discharge?: number
  degradation_eur_per_mwh?: number
  soc_min?: number
  soc_max?: number
  soc_init?: number
  p_headroom_mw?: number | null
  soc_reserve_lo?: number
  soc_reserve_hi?: number
  gfm_tariff_eur_per_mw_h?: number
  gfm_tariff_eur_per_mvas_h?: number
  include_timeseries?: boolean
  frequency_event?: FrequencyEventInput | null
  weak_grid?: WeakGridInput | null
}

export interface GfmDispatchSummary {
  gross_energy_revenue_eur: number
  degradation_cost_eur: number
  charged_grid_mwh: number
  discharged_grid_mwh: number
  conversion_losses_mwh: number
  equivalent_full_cycles: number
  soc_init: number
  soc_final: number
  soc_min_observed: number
  soc_max_observed: number
  peak_charge_mw: number
  peak_discharge_mw: number
  energy_balance_residual_mwh: number
}

export interface GfmDispatchTimeseries {
  gfl_dispatch_mw: number[]
  gfl_soc: number[]
  gfm_dispatch_mw: number[]
  gfm_soc: number[]
}

export interface FrequencyEventModeResult {
  control_mode: string
  event_type: string
  f_nom_hz: number
  delta_p_mw: number
  h_eff_s: number
  rocof_initial_hz_per_s: number
  rocof_max_abs_hz_per_s: number
  rocof_500ms_hz_per_s: number
  rocof_500ms_abs_hz_per_s: number
  f_nadir_hz: number
  t_nadir_s: number
  f_zenith_hz: number
  f_settling_hz: number
  rocof_compliant: boolean
  nadir_compliant: boolean
  zenith_compliant: boolean
  rfg_compliant: boolean
  timeseries?: {
    time_s: number[]
    frequency_hz: number[]
    rocof_hz_per_s: number[]
    bess_delta_p_mw: number[]
  }
}

export interface FrequencyEventComparison {
  event_type: string
  gfm: FrequencyEventModeResult
  gfl: FrequencyEventModeResult
  no_bess: FrequencyEventModeResult
  rocof_initial_reduction_hz_per_s: number
  rocof_initial_reduction_pct: number
  rocof_500ms_reduction_hz_per_s: number
  rocof_500ms_reduction_pct: number
  nadir_improvement_mhz: number
  zenith_improvement_mhz: number
  extremum_improvement_mhz: number
  compliance_rescued: boolean
  gfm_dominates_rocof: boolean
  gfm_dominates_extremum: boolean
}

export interface WeakGridScreening {
  s_sc_mva: number
  p_der_mw: number
  s_inv_mva: number
  v_poc_kv: number
  colocated_ibr_total_mw: number
  p_coupled_mw: number
  scr: number
  escr: number
  grid_strength: 'strong' | 'moderate' | 'weak' | 'very_weak'
  is_weak_grid: boolean
  gfl_pll_instability_risk: boolean
  gfm_required: boolean
  escr_target: number
  delta_s_sc_required_mva: number
  min_gfm_capacity_mva: number
  min_gfm_inertia_mvas: number
  gfm_sc_contribution_mva: number
  escr_post_gfm: number
  bess_restores_target_escr: boolean
  i_rated_ka: number
  i_fault_max_ka: number
  i_fault_headroom_ka: number
  z_th_ohm: number
  r_th_ohm: number
  x_th_ohm: number
  z_th_pu: number
}

export interface GridFormingBessResponse {
  n_steps: number
  dt_hours: number
  total_hours: number
  p_rated_mw: number
  e_capacity_mwh: number
  s_inv_mva: number
  h_vsm_s: number
  virtual_inertia_mvas: number
  p_headroom_mw: number
  p_available_arbitrage_mw: number
  soc_band_gfl: number[]
  soc_band_gfm: number[]
  e_reserve_lo_mwh: number
  e_reserve_hi_mwh: number
  gfl_arbitrage_revenue_eur: number
  gfm_arbitrage_revenue_eur: number
  gfm_power_service_revenue_eur: number
  gfm_inertia_service_revenue_eur: number
  gfm_stability_service_revenue_eur: number
  gfm_total_revenue_eur: number
  headroom_opportunity_cost_eur: number
  net_gfm_value_delta_eur: number
  breakeven_tariff_eur_per_mw_h: number | null
  breakeven_tariff_eur_per_mvas_h: number | null
  min_guaranteed_power_headroom_mw: number
  min_guaranteed_soc_reserve_lo: number
  min_guaranteed_soc_reserve_hi: number
  gfl_dispatch_summary: GfmDispatchSummary
  gfm_dispatch_summary: GfmDispatchSummary
  timeseries: GfmDispatchTimeseries | null
  frequency_event_comparison: FrequencyEventComparison | null
  weak_grid_screening: WeakGridScreening | null
  hydrated_from_environment: EnvironmentHydrationMetadata | null
}

// ─── 3. EU Core FBMC & 70% MinRAM Coupling ──────────────────────────────────

export interface FbmcBidInput {
  price_eur_mwh: number
  quantity_mw: number
  bid_id?: string | null
}

export interface FbmcZoneBidsInput {
  supply: FbmcBidInput[]
  demand: FbmcBidInput[]
}

export interface FbmcNpBoundsInput {
  np_min_mw?: number | null
  np_max_mw?: number | null
}

export interface FbmcCnecInput {
  cnec_id: string
  ptdf: Record<string, number>
  f_max_mw?: number | null
  f_ref_mw?: number
  frm_mw?: number
  fav_mw?: number
  ram_mw?: number | null
  presolved?: boolean
}

export interface FbmcPeriodInput {
  period_id?: string | number | null
  mtu_hours?: number | null
  zonal_bids: Record<string, FbmcZoneBidsInput>
  cnecs?: FbmcCnecInput[] | null
  np_bounds?: Record<string, FbmcNpBoundsInput> | null
}

export interface FbmcZonalRequest {
  environment_id?: number | null
  zones: string[]
  cnecs?: FbmcCnecInput[]
  np_bounds?: Record<string, FbmcNpBoundsInput> | null
  periods: FbmcPeriodInput[]
  mtu_hours?: number
  minram_fraction?: number
  price_floor_eur_mwh?: number
  price_cap_eur_mwh?: number
  include_period_details?: boolean
  include_bid_dispatch?: boolean
}

export interface FbmcIsolatedKpis {
  total_welfare_eur: number
  total_consumer_surplus_eur: number
  total_producer_surplus_eur: number
  average_zonal_prices_eur_mwh: Record<string, number>
  price_convergence_rate_pct: number
  average_max_price_spread_eur_mwh: number
}

export interface FbmcCoupledKpis {
  feasible_periods: number
  infeasible_periods: number
  iteration_limit_periods: number
  total_welfare_eur: number
  total_consumer_surplus_eur: number
  total_producer_surplus_eur: number
  total_congestion_rent_eur: number
  total_cnec_congestion_rent_eur: number
  total_np_bound_congestion_rent_eur: number
  congestion_rent_by_cnec_eur: Record<string, number>
  binding_hours_by_cnec: Record<string, number>
  binding_periods_by_cnec: Record<string, number>
  average_zonal_prices_eur_mwh: Record<string, number>
  price_convergence_rate_pct: number
  average_max_price_spread_eur_mwh: number
  total_net_export_mwh_by_zone: Record<string, number>
  gross_export_mwh_by_zone: Record<string, number>
  gross_import_mwh_by_zone: Record<string, number>
  total_cross_zonal_exchange_mwh: number
}

export interface FbmcBaselineDeltas {
  fbmc_vs_isolated_welfare_gain_eur: number
  minram70_vs_fbmc_welfare_gain_eur: number
  minram70_vs_isolated_welfare_gain_eur: number
  fbmc_vs_isolated_price_convergence_delta_pp: number
  minram70_vs_fbmc_price_convergence_delta_pp: number
  fbmc_vs_isolated_spread_reduction_eur_mwh: number
  minram70_vs_fbmc_spread_reduction_eur_mwh: number
  minram70_vs_fbmc_congestion_rent_delta_eur: number
  minram70_unlocked_feasible_periods: number
  all_feasible_periods_fbmc_dominates_isolated: boolean
  all_feasible_periods_minram70_dominates_fbmc: boolean
}

export interface FbmcMinramCompliance {
  minram_fraction: number
  total_cnec_observations: number
  compliant_cnec_observations: number
  non_compliant_cnec_observations: number
  compliance_rate_pct: number
  fully_compliant_periods: number
  total_minram_uplift_mw_hours: number
  per_cnec_compliance_rate_pct: Record<string, number>
}

export interface FbmcPeriodClearingSnapshot {
  status: string
  social_welfare_eur: number
  zonal_prices_eur_mwh: Record<string, number>
  net_positions_mw?: Record<string, number>
  max_price_spread_eur_mwh: number
  price_converged: boolean
}

export interface FbmcPeriodDetail {
  period_id: string | number
  mtu_hours: number
  isolated: FbmcPeriodClearingSnapshot
  fbmc: FbmcPeriodClearingSnapshot
  minram70: FbmcPeriodClearingSnapshot
  welfare_gain_fbmc_vs_isolated_eur: number | null
  welfare_gain_minram70_vs_fbmc_eur: number | null
}

export interface FbmcZonalResponse {
  period_count: number
  feasible_fbmc_periods: number
  infeasible_fbmc_periods: number
  iteration_limit_fbmc_periods: number
  feasible_minram70_periods: number
  infeasible_minram70_periods: number
  iteration_limit_minram70_periods: number
  total_mtu_hours: number
  isolated_kpis: FbmcIsolatedKpis
  fbmc_kpis: FbmcCoupledKpis
  minram70_kpis: FbmcCoupledKpis
  baseline_deltas: FbmcBaselineDeltas
  minram_compliance: FbmcMinramCompliance
  periods: FbmcPeriodDetail[]
  hydrated_from_environment: EnvironmentHydrationMetadata | null
}

// ─── API Client Functions ───────────────────────────────────────────────────

export function runStochasticCvar(
  token: string,
  payload: StochasticCvarRequest,
  options?: { signal?: AbortSignal },
): Promise<StochasticCvarResponse> {
  return apiFetch<StochasticCvarResponse>('/stochastic-stability/stochastic-cvar', {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
    signal: options?.signal,
  })
}

export function runGridFormingBess(
  token: string,
  payload: GridFormingBessRequest,
  options?: { signal?: AbortSignal },
): Promise<GridFormingBessResponse> {
  return apiFetch<GridFormingBessResponse>('/stochastic-stability/grid-forming-bess', {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
    signal: options?.signal,
  })
}

export function runFbmcZonal(
  token: string,
  payload: FbmcZonalRequest,
  options?: { signal?: AbortSignal },
): Promise<FbmcZonalResponse> {
  return apiFetch<FbmcZonalResponse>('/stochastic-stability/fbmc-zonal', {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
    signal: options?.signal,
  })
}
