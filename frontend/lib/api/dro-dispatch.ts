import { apiFetch } from '@/lib/api/core'

export type DroDataSource =
  | 'database_environment_with_user_scenarios'
  | 'user_supplied'
  | 'sample_preset'

export interface DroBatteryConfig {
  capacity_kwh: number
  max_charge_kw?: number | null
  max_discharge_kw?: number | null
  max_power_kw?: number | null
  charge_efficiency?: number
  discharge_efficiency?: number
  soc_min_fraction?: number
  soc_max_fraction?: number
  initial_soc_fraction?: number
  self_discharge_rate_per_hour?: number
  terminal_soc_mode?: 'free' | 'cyclic' | 'at_least_initial'
  degradation_eur_per_kwh?: number
}

export interface DroScenarioInput {
  scenario_id: string
  probability: number
  demand_kw: number[]
  pv_kw?: number[] | null
  da_import_price_eur_per_kwh?: number[] | null
  da_export_price_eur_per_kwh?: number[] | null
  imb_deficit_price_eur_per_kwh?: number[] | null
  imb_surplus_price_eur_per_kwh?: number[] | null
}

export interface OutOfSampleShiftConfig {
  mean_shift_kw: number
  variance_scale: number
  tail_spike_kw: number
  tail_probability: number
  n_test_scenarios: number
  seed: number
}

export interface DroBaseRequest {
  environment_id?: number | null
  is_sample_preset?: boolean
  dt_hours?: number
  grid_import_limit_kw?: number | null
  grid_export_limit_kw?: number | null
  battery?: DroBatteryConfig | null
  da_import_price_eur_per_kwh?: number[] | null
  da_export_price_eur_per_kwh?: number[] | null
  imb_deficit_price_eur_per_kwh?: number[] | null
  imb_surplus_price_eur_per_kwh?: number[] | null
  allow_pv_curtailment?: boolean
  pv_curtailment_cost_eur_per_kwh?: number
  allow_load_shedding?: boolean
  voll_eur_per_kwh?: number
  demand_charge_eur_per_kw?: number
  risk_aversion?: number
  cvar_alpha?: number
  support_margin_kw?: number
  net_load_min_kw?: number[] | null
  net_load_max_kw?: number[] | null
  scenarios: DroScenarioInput[]
  out_of_sample_shift?: OutOfSampleShiftConfig | null
}

export interface DroDispatchSolveRequest extends DroBaseRequest {
  wasserstein_radius_kwh: number
}

export interface DroRadiusFrontierRequest extends DroBaseRequest {
  radii_kwh?: number[]
}

export interface DroFirstStageSchedule {
  da_buy_kw: number[]
  da_sell_kw: number[]
  da_net_kw: number[]
  da_buy_kwh: number
  da_sell_kwh: number
}

export interface DroScenarioDetail {
  scenario_id: string
  probability: number
  nominal_cost_eur: number
  worst_case_scenario_cost_eur: number
  da_cost_eur: number
  imbalance_cost_eur: number
  degradation_cost_eur: number
  curtailment_cost_eur: number
  load_shedding_cost_eur: number
  demand_charge_eur: number
  peak_import_kw: number
  net_grid_kw: number[]
  imb_up_kw: number[]
  imb_dn_kw: number[]
  battery_charge_kw: number[]
  battery_discharge_kw: number[]
  battery_soc_kwh: number[]
  pv_curtailment_kw: number[]
  load_shedding_kw: number[]
  max_energy_balance_residual_kw: number
  max_soc_residual_kwh: number
}

export interface DroComparatorSummary {
  strategy: string
  first_stage: DroFirstStageSchedule
  in_sample_expected_cost_eur: number
  in_sample_cvar95_eur: number
  in_sample_cvar_alpha_eur: number
  in_sample_worst_case_cost_eur: number
  oos_expected_cost_eur: number
  oos_var95_eur: number
  oos_cvar95_eur: number
  oos_worst_case_cost_eur: number
  oos_expected_imbalance_up_kwh: number
  oos_expected_imbalance_dn_kwh: number
  oos_total_imbalance_volume_kwh: number
  oos_expected_load_shedding_kwh: number
  mean_soc_kwh: number[]
  min_soc_kwh: number[]
  max_soc_kwh: number[]
  all_physics_bounds_respected: boolean
}

export interface DroSaaSummary extends DroComparatorSummary {
  in_sample_objective_eur: number
  dual_lambda_eur_per_kwh: number
}

export interface DroWdroSolutionSummary extends DroComparatorSummary {
  in_sample_nominal_cost_eur: number
  dual_lambda_eur_per_kwh: number
  scenarios: DroScenarioDetail[]
}

export interface DroSupportBounds {
  net_load_min_kw: number[]
  net_load_max_kw: number[]
}

export interface DroBaselineDelta {
  in_sample_worst_case_cost_eur: number
  in_sample_nominal_cost_eur: number
  price_of_robustness_eur: number
  dual_lambda_eur_per_kwh: number
  oos_expected_cost_vs_p50_delta_eur: number
  oos_expected_cost_vs_saa_delta_eur: number
  oos_cvar95_vs_p50_delta_eur: number
  oos_cvar95_vs_saa_delta_eur: number
  tail_cost_reduction_vs_p50_pct: number
  tail_cost_reduction_vs_saa_pct: number
  imbalance_volume_delta_vs_p50_kwh: number
  da_hedge_shift_kwh: number
  all_physics_bounds_respected: boolean
}

export interface DroDispatchSolveResponse {
  status: string
  data_source: DroDataSource
  environment_id: number | null
  hydration_notes: string[]
  horizon_steps: number
  dt_hours: number
  scenario_count: number
  wasserstein_radius_kwh: number
  support_margin_kw: number
  risk_aversion: number
  cvar_alpha: number
  dual_lambda_eur_per_kwh: number
  support_bounds: DroSupportBounds
  out_of_sample_config: OutOfSampleShiftConfig
  deterministic_p50_baseline: DroComparatorSummary
  empirical_saa_baseline: DroSaaSummary
  wdro_solution: DroWdroSolutionSummary
  baseline_delta: DroBaselineDelta
}

export interface DroFrontierPoint {
  radius_kwh: number
  worst_case_objective_eur: number
  nominal_expected_cost_eur: number
  dual_lambda_eur_per_kwh: number
  oos_expected_cost_eur: number
  oos_cvar95_eur: number
  oos_worst_case_cost_eur: number
  da_hedge_shift_kwh: number
  price_of_robustness_eur: number
  all_physics_bounds_respected: boolean
}

export interface DroRadiusFrontierResponse {
  status: string
  data_source: DroDataSource
  environment_id: number | null
  hydration_notes: string[]
  horizon_steps: number
  dt_hours: number
  scenario_count: number
  risk_aversion: number
  cvar_alpha: number
  radii_kwh: number[]
  out_of_sample_config: OutOfSampleShiftConfig
  deterministic_p50_baseline: DroComparatorSummary
  points: DroFrontierPoint[]
  recommended_radius_kwh: number
  recommended_point: DroFrontierPoint
  monotonicity_verified: boolean
}

/**
 * Labelled sample preset representing an asymmetric EU BRP deficit-penalty 24 h day
 * with 4 forecast scenarios (clear sky to heavy cloud-cover) and a cloud-drop tail shift.
 */
export const SAMPLE_DRO_BRP_PRESET: Omit<DroDispatchSolveRequest, 'environment_id'> = {
  is_sample_preset: true,
  dt_hours: 1.0,
  grid_import_limit_kw: 150.0,
  grid_export_limit_kw: 100.0,
  battery: {
    capacity_kwh: 120.0,
    max_charge_kw: 40.0,
    max_discharge_kw: 40.0,
    charge_efficiency: 0.95,
    discharge_efficiency: 0.95,
    soc_min_fraction: 0.1,
    soc_max_fraction: 0.9,
    initial_soc_fraction: 0.5,
    terminal_soc_mode: 'at_least_initial',
    degradation_eur_per_kwh: 0.01,
  },
  da_import_price_eur_per_kwh: [
    0.08, 0.07, 0.07, 0.07, 0.08, 0.09,
    0.11, 0.13, 0.14, 0.13, 0.11, 0.10,
    0.09, 0.09, 0.10, 0.12, 0.15, 0.18,
    0.19, 0.17, 0.14, 0.12, 0.10, 0.09,
  ],
  da_export_price_eur_per_kwh: [
    0.07, 0.06, 0.06, 0.06, 0.07, 0.08,
    0.10, 0.12, 0.13, 0.12, 0.10, 0.09,
    0.08, 0.08, 0.09, 0.11, 0.14, 0.17,
    0.18, 0.16, 0.13, 0.11, 0.09, 0.08,
  ],
  imb_deficit_price_eur_per_kwh: [
    0.26, 0.24, 0.24, 0.24, 0.26, 0.28,
    0.34, 0.38, 0.42, 0.40, 0.36, 0.34,
    0.34, 0.34, 0.36, 0.40, 0.46, 0.52,
    0.54, 0.48, 0.40, 0.34, 0.28, 0.26,
  ],
  imb_surplus_price_eur_per_kwh: [
    0.03, 0.03, 0.02, 0.02, 0.03, 0.03,
    0.04, 0.04, 0.04, 0.04, 0.03, 0.02,
    0.02, 0.02, 0.03, 0.04, 0.05, 0.05,
    0.05, 0.04, 0.04, 0.03, 0.03, 0.03,
  ],
  risk_aversion: 0.0,
  cvar_alpha: 0.95,
  wasserstein_radius_kwh: 15.0,
  support_margin_kw: 15.0,
  scenarios: [
    {
      scenario_id: 'clear_sky_low',
      probability: 0.25,
      demand_kw: [
        18, 16, 15, 15, 16, 18, 23, 28, 32, 34, 34, 33,
        32, 32, 33, 35, 39, 44, 46, 42, 36, 30, 24, 20,
      ],
      pv_kw: [
        0, 0, 0, 0, 0, 1, 5, 14, 24, 34, 42, 46,
        48, 45, 39, 30, 18, 8, 2, 0, 0, 0, 0, 0,
      ],
    },
    {
      scenario_id: 'nominal_forecast',
      probability: 0.40,
      demand_kw: [
        20, 18, 17, 17, 18, 21, 26, 32, 36, 38, 38, 37,
        36, 36, 37, 40, 44, 50, 52, 47, 41, 34, 27, 22,
      ],
      pv_kw: [
        0, 0, 0, 0, 0, 0.5, 3, 10, 18, 26, 32, 35,
        36, 33, 28, 21, 12, 5, 1, 0, 0, 0, 0, 0,
      ],
    },
    {
      scenario_id: 'partly_cloudy',
      probability: 0.20,
      demand_kw: [
        22, 20, 19, 19, 20, 23, 29, 35, 40, 42, 42, 41,
        40, 40, 41, 44, 49, 55, 57, 52, 45, 37, 30, 24,
      ],
      pv_kw: [
        0, 0, 0, 0, 0, 0, 2, 6, 12, 16, 20, 22,
        22, 20, 17, 12, 7, 2, 0, 0, 0, 0, 0, 0,
      ],
    },
    {
      scenario_id: 'overcast_ramp',
      probability: 0.15,
      demand_kw: [
        24, 22, 21, 21, 22, 26, 32, 39, 44, 47, 47, 46,
        45, 45, 46, 50, 55, 62, 64, 58, 50, 41, 33, 27,
      ],
      pv_kw: [
        0, 0, 0, 0, 0, 0, 1, 3, 6, 8, 10, 11,
        11, 10, 8, 6, 3, 1, 0, 0, 0, 0, 0, 0,
      ],
    },
  ],
  out_of_sample_shift: {
    mean_shift_kw: 4.0,
    variance_scale: 1.3,
    tail_spike_kw: 16.0,
    tail_probability: 0.25,
    n_test_scenarios: 24,
    seed: 42,
  },
}

export const DEFAULT_FRONTIER_RADII_KWH: number[] = [0.0, 2.5, 5.0, 10.0, 20.0, 40.0]

export function solveDroDispatch(
  token: string,
  request: DroDispatchSolveRequest,
): Promise<DroDispatchSolveResponse> {
  return apiFetch<DroDispatchSolveResponse>('/dro-dispatch/solve', {
    method: 'POST',
    token,
    body: JSON.stringify(request),
    cache: 'no-store',
  })
}

export function getDroRadiusFrontier(
  token: string,
  request: DroRadiusFrontierRequest,
): Promise<DroRadiusFrontierResponse> {
  return apiFetch<DroRadiusFrontierResponse>('/dro-dispatch/radius-frontier', {
    method: 'POST',
    token,
    body: JSON.stringify(request),
    cache: 'no-store',
  })
}
