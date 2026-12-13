import { apiFetch } from '@/lib/api/core'

export type DispatchDataSource =
  | 'database_simulation'
  | 'database_environment_with_user_series'
  | 'user_supplied'
  | 'sample_preset'

export interface RollingBessConfig {
  capacity_kwh: number
  max_charge_kw: number
  max_discharge_kw: number
  min_soc?: number
  max_soc?: number
  initial_soc?: number
  charge_efficiency?: number
  discharge_efficiency?: number
}

export interface IntradayBessConfig {
  capacity_kwh: number
  max_charge_kw: number
  max_discharge_kw: number
  charge_efficiency?: number
  discharge_efficiency?: number
  soc_min_kwh?: number | null
  soc_max_kwh?: number | null
  soc_init_kwh?: number | null
  terminal_soc_min_kwh?: number | null
  terminal_soc_max_kwh?: number | null
  enforce_cyclic_soc?: boolean
  degradation_cost_eur_per_kwh?: number
}

export interface OrderBookTierInput {
  price_eur_per_kwh: number
  volume_kw: number
}

export interface OrderBookProbeRequest {
  requested_kw: number
  dt_hours?: number
  ask_tiers?: OrderBookTierInput[] | null
  bid_tiers?: OrderBookTierInput[] | null
  id_ask_price_eur_per_kwh?: number | null
  id_bid_price_eur_per_kwh?: number | null
  id_liquidity_limit_kw?: number | null
  id_fee_eur_per_kwh?: number
  gate_open?: boolean
}

export interface StudyManifestRequest {
  environment_id?: number | null
  site_config?: Record<string, unknown> | null
  site_hash?: string | null
  dataset_version: string
  dataset_hash: string
  algorithm_id: string
  algorithm_params?: Record<string, unknown> | null
  baseline_id: string
  seed?: number
  horizon_steps: number
  timestep_minutes: number
}

export interface StudyManifestResponse {
  manifest_version: string
  site_hash: string
  dataset_version: string
  dataset_hash: string
  algorithm_id: string
  algorithm_params_hash: string
  baseline_id: string
  seed: number
  horizon_steps: number
  timestep_minutes: number
  study_fingerprint_sha256: string
}

export interface RollingHorizonStudyRequest {
  environment_id?: number | null
  simulation_id?: number | null
  committed_schedule_kw?: number[] | null
  actual_load_kw?: number[] | null
  actual_pv_kw?: number[] | null
  forecast_load_kw?: number[] | null
  forecast_pv_kw?: number[] | null
  load_error_pct?: number
  pv_error_pct?: number
  timestep_minutes?: number
  lookahead_steps?: number
  bess?: RollingBessConfig | null
  grid_import_limit_kw?: number | null
  grid_export_limit_kw?: number | null
  imbalance_price_eur_per_mwh?: number | number[]
  retail_tariff_eur_per_mwh?: number | number[]
  co2_kg_per_kwh?: number
  baseline_label?: string
  is_sample_preset?: boolean
  scorecard_targets?: Record<string, number> | null
  seed?: number
}

export interface RollingHorizonSeries {
  net_grid_kw: number[]
  bess_power_kw: number[]
  soc: number[]
  pv_curtailment_kw: number[]
  deviation_kw: number[]
  baseline_net_grid_kw: number[]
  baseline_deviation_kw: number[]
}

export interface RollingHorizonSummary {
  total_load_kwh: number
  total_pv_available_kwh: number
  total_pv_curtailed_kwh: number
  total_grid_import_kwh: number
  total_grid_export_kwh: number
  baseline_grid_import_kwh: number
  baseline_grid_export_kwh: number
  total_bess_charge_kwh: number
  total_bess_discharge_kwh: number
  initial_bess_energy_kwh: number
  final_bess_energy_kwh: number
  bess_energy_balance_error_kwh: number
  total_deviation_kwh: number
  baseline_total_deviation_kwh: number
  deviation_reduction_pct: number
  imbalance_cost_eur: number
  baseline_imbalance_cost_eur: number
  imbalance_cost_delta_eur: number
  retail_import_cost_eur: number
  baseline_retail_import_cost_eur: number
  avoided_cost_eur: number
  baseline_avoided_cost_eur: number
  market_revenue_eur: number
  self_consumption_pct: number
  baseline_self_consumption_pct: number
  self_sufficiency_pct: number
  baseline_self_sufficiency_pct: number
  peak_import_kw: number
  baseline_peak_import_kw: number
  co2_kg: number
  baseline_co2_kg: number
  zero_export_violations: number
  import_limit_violations: number
  soc_violations: number
}

export interface ScorecardDeltaEntry {
  candidate: number | null
  baseline: number | null
  delta_abs: number | null
  delta_pct: number | null
}

export interface ScorecardObjectiveEntry extends ScorecardDeltaEntry {
  objective: string
  metric: string
  direction: 'lower_is_better' | 'higher_is_better'
  target_delta_pct: number
  met: boolean | null
}

export interface DigiresScorecard {
  objectives: Record<string, ScorecardObjectiveEntry>
  revenue_streams: {
    market_revenue_eur: ScorecardDeltaEntry
    avoided_cost_eur: ScorecardDeltaEntry
    streams_separated: boolean
  }
  metrics: Record<string, ScorecardDeltaEntry>
  targets_met_count: number
  targets_evaluated_count: number
  all_evaluated_targets_met: boolean
}

export interface RollingHorizonStudyResponse {
  data_source: DispatchDataSource
  baseline_label: string
  environment_id: number | null
  simulation_id: number | null
  hydration_notes: string[]
  horizon_steps: number
  timestep_minutes: number
  lookahead_steps: number
  series: RollingHorizonSeries
  summary: RollingHorizonSummary
  scorecard: DigiresScorecard
  algorithm_params: Record<string, unknown>
  manifest: StudyManifestResponse
}

export interface IntradayRedispatchRequest {
  environment_id?: number | null
  simulation_id?: number | null
  is_sample_preset?: boolean
  da_demand_forecast_kw?: number[] | null
  da_pv_forecast_kw?: number[] | null
  id_demand_forecast_kw?: number[] | null
  id_pv_forecast_kw?: number[] | null
  actual_demand_kw?: number[] | null
  actual_pv_kw?: number[] | null
  da_import_price_eur_per_kwh?: number[] | null
  da_export_price_eur_per_kwh?: number[] | null
  imb_deficit_price_eur_per_kwh?: number[] | null
  imb_surplus_price_eur_per_kwh?: number[] | null
  expected_imb_deficit_price_eur_per_kwh?: number[] | null
  expected_imb_surplus_price_eur_per_kwh?: number[] | null
  id_ask_price_eur_per_kwh?: number[] | null
  id_bid_price_eur_per_kwh?: number[] | null
  id_liquidity_limit_kw?: number | number[] | null
  id_ask_tiers?: OrderBookTierInput[][] | null
  id_bid_tiers?: OrderBookTierInput[][] | null
  id_fee_eur_per_kwh?: number
  id_gate_open?: boolean[] | null
  da_position_kw?: number[] | null
  da_bess_charge_kw?: number[] | null
  da_bess_discharge_kw?: number[] | null
  bess?: IntradayBessConfig | null
  dt_hours?: number
  grid_import_limit_kw?: number | number[] | null
  grid_export_limit_kw?: number | number[] | null
  allow_pv_curtailment?: boolean
  voll_eur_per_kwh?: number
  order_book_probe?: OrderBookProbeRequest | null
}

export interface IntradayBenchmarkSummary {
  total_cost_eur: number
  da_cost_eur: number
  id_trade_cost_eur: number
  id_fee_eur: number
  brp_imbalance_cost_eur: number
  degradation_cost_eur: number
  voll_cost_eur: number
  total_imbalance_up_kwh: number
  total_imbalance_dn_kwh: number
  total_imbalance_volume_kwh: number
  total_bess_charge_kwh: number
  total_bess_discharge_kwh: number
  total_pv_curtailment_kwh: number
  total_load_shed_kwh: number
  final_soc_kwh: number
  max_kirchhoff_residual_kw: number
  max_soc_residual_kwh: number
}

export interface IntradayRedispatchDeltas {
  rt_bess_vs_hold_da_savings_eur: number
  id_rt_vs_hold_da_savings_eur: number
  id_rt_vs_rt_bess_savings_eur: number
  information_regret_eur: number
  hold_da_information_regret_eur: number
  rt_bess_information_regret_eur: number
  imbalance_volume_reduction_vs_hold_da_kwh: number
  imbalance_volume_reduction_vs_rt_bess_kwh: number
}

export interface IntradayRedispatchResponse {
  data_source: DispatchDataSource
  environment_id: number | null
  simulation_id: number | null
  hydration_notes: string[]
  horizon_steps: number
  dt_hours: number
  stage1_day_ahead: Record<string, unknown>
  stage2_intraday: Record<string, unknown>
  stage3_realtime: Record<string, unknown>
  benchmarks: {
    hold_da_baseline: IntradayBenchmarkSummary
    rt_bess_only: IntradayBenchmarkSummary
    id_and_rt_redispatch: IntradayBenchmarkSummary
    perfect_foresight_oracle: IntradayBenchmarkSummary
  }
  deltas: IntradayRedispatchDeltas
  total_cost_eur: number
  da_cost_eur: number
  id_trade_cost_eur: number
  id_fee_eur: number
  brp_imbalance_cost_eur: number
  degradation_cost_eur: number
  voll_cost_eur: number
  order_book_clearing: Record<string, unknown> | null
}

export function runRollingHorizonStudy(
  token: string,
  payload: RollingHorizonStudyRequest,
): Promise<RollingHorizonStudyResponse> {
  return apiFetch<RollingHorizonStudyResponse>('/dispatch-studies/rolling-horizon', {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
  })
}

export function runIntradayRedispatchStudy(
  token: string,
  payload: IntradayRedispatchRequest,
): Promise<IntradayRedispatchResponse> {
  return apiFetch<IntradayRedispatchResponse>('/dispatch-studies/intraday-redispatch', {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
  })
}

export function buildStudyManifest(
  token: string,
  payload: StudyManifestRequest,
): Promise<StudyManifestResponse> {
  return apiFetch<StudyManifestResponse>('/dispatch-studies/study-manifest', {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
  })
}

/** Explicitly labelled 24h sample scenario for interactive exploration when no simulation is selected. */
export function createSampleRollingHorizonRequest(
  overrides: Partial<RollingHorizonStudyRequest> = {},
): RollingHorizonStudyRequest {
  const forecastLoad = [
    18, 16, 15, 15, 16, 20, 28, 36, 42, 40, 38, 36,
    35, 34, 36, 40, 48, 56, 60, 54, 44, 36, 28, 22,
  ]
  const forecastPv = [
    0, 0, 0, 0, 0, 1, 6, 16, 28, 40, 48, 52,
    54, 50, 42, 32, 20, 9, 2, 0, 0, 0, 0, 0,
  ]
  const actualLoad = [
    19, 17, 15, 16, 17, 22, 30, 39, 44, 41, 37, 35,
    36, 37, 40, 45, 54, 62, 66, 58, 47, 38, 29, 23,
  ]
  const actualPv = [
    0, 0, 0, 0, 0, 1, 5, 14, 24, 34, 56, 62,
    60, 44, 36, 26, 15, 7, 1, 0, 0, 0, 0, 0,
  ]
  const committedSchedule = forecastLoad.map((load, idx) =>
    Number((load - forecastPv[idx]).toFixed(2)),
  )
  const imbalancePrice = [
    105, 100, 95, 95, 100, 115, 130, 150, 145, 130, 120, 115,
    115, 125, 140, 165, 210, 260, 280, 230, 175, 145, 125, 110,
  ]
  const retailTariff = [
    210, 205, 200, 200, 205, 220, 245, 270, 265, 250, 240, 235,
    235, 245, 260, 285, 315, 340, 350, 320, 285, 260, 235, 220,
  ]

  return {
    committed_schedule_kw: committedSchedule,
    actual_load_kw: actualLoad,
    actual_pv_kw: actualPv,
    forecast_load_kw: forecastLoad,
    forecast_pv_kw: forecastPv,
    timestep_minutes: 60,
    lookahead_steps: 4,
    bess: {
      capacity_kwh: 160,
      max_charge_kw: 50,
      max_discharge_kw: 50,
      min_soc: 0.1,
      max_soc: 0.9,
      initial_soc: 0.5,
      charge_efficiency: 0.95,
      discharge_efficiency: 0.95,
    },
    grid_import_limit_kw: 55,
    grid_export_limit_kw: 0,
    imbalance_price_eur_per_mwh: imbalancePrice,
    retail_tariff_eur_per_mwh: retailTariff,
    co2_kg_per_kwh: 0.25,
    baseline_label: 'uncontrolled_baseline',
    is_sample_preset: true,
    seed: 42,
    ...overrides,
  }
}

/** Explicitly labelled 24h sample scenario for 3-stage DA -> SIDC Intraday -> RT BESS re-dispatch. */
export function createSampleIntradayRedispatchRequest(
  overrides: Partial<IntradayRedispatchRequest> = {},
): IntradayRedispatchRequest {
  const daDemand = [
    18, 16, 15, 15, 16, 20, 28, 36, 42, 40, 38, 36,
    35, 34, 36, 40, 48, 56, 60, 54, 44, 36, 28, 22,
  ]
  const daPv = [
    0, 0, 0, 0, 0, 1, 6, 16, 28, 40, 48, 52,
    54, 50, 42, 32, 20, 9, 2, 0, 0, 0, 0, 0,
  ]
  const idDemand = [
    19, 17, 15, 16, 17, 21, 29, 38, 44, 41, 37, 35,
    36, 36, 39, 44, 53, 61, 65, 57, 46, 38, 29, 23,
  ]
  const idPv = [
    0, 0, 0, 0, 0, 1, 5, 15, 25, 35, 55, 60,
    58, 45, 37, 27, 16, 7, 1, 0, 0, 0, 0, 0,
  ]
  const actualDemand = [
    19, 17, 15, 16, 17, 22, 30, 39, 44, 41, 37, 35,
    36, 37, 40, 45, 54, 62, 66, 58, 47, 38, 29, 23,
  ]
  const actualPv = [
    0, 0, 0, 0, 0, 1, 5, 14, 24, 34, 56, 62,
    60, 44, 36, 26, 15, 7, 1, 0, 0, 0, 0, 0,
  ]
  const daImport = [
    0.14, 0.13, 0.12, 0.12, 0.13, 0.15, 0.18, 0.21, 0.20, 0.18, 0.16, 0.15,
    0.15, 0.16, 0.18, 0.21, 0.25, 0.29, 0.31, 0.27, 0.23, 0.20, 0.17, 0.15,
  ]
  const daExport = daImport.map((p) => Number((p * 0.45).toFixed(4)))
  const imbDeficit = daImport.map((p) => Number((p * 1.85).toFixed(4)))
  const imbSurplus = daImport.map((p) => Number((p * 0.2).toFixed(4)))
  const idAsk = daImport.map((p) => Number((p * 1.18).toFixed(4)))
  const idBid = daImport.map((p) => Number((p * 0.65).toFixed(4)))

  return {
    is_sample_preset: true,
    da_demand_forecast_kw: daDemand,
    da_pv_forecast_kw: daPv,
    id_demand_forecast_kw: idDemand,
    id_pv_forecast_kw: idPv,
    actual_demand_kw: actualDemand,
    actual_pv_kw: actualPv,
    da_import_price_eur_per_kwh: daImport,
    da_export_price_eur_per_kwh: daExport,
    imb_deficit_price_eur_per_kwh: imbDeficit,
    imb_surplus_price_eur_per_kwh: imbSurplus,
    id_ask_price_eur_per_kwh: idAsk,
    id_bid_price_eur_per_kwh: idBid,
    id_liquidity_limit_kw: 40,
    id_fee_eur_per_kwh: 0.002,
    bess: {
      capacity_kwh: 160,
      max_charge_kw: 50,
      max_discharge_kw: 50,
      charge_efficiency: 0.95,
      discharge_efficiency: 0.95,
      soc_min_kwh: 16,
      soc_max_kwh: 144,
      soc_init_kwh: 80,
      enforce_cyclic_soc: false,
      degradation_cost_eur_per_kwh: 0.01,
    },
    dt_hours: 1.0,
    voll_eur_per_kwh: 10.0,
    order_book_probe: {
      requested_kw: 15,
      dt_hours: 1.0,
      ask_tiers: [
        { price_eur_per_kwh: 0.22, volume_kw: 10 },
        { price_eur_per_kwh: 0.26, volume_kw: 15 },
      ],
      bid_tiers: [
        { price_eur_per_kwh: 0.16, volume_kw: 12 },
        { price_eur_per_kwh: 0.13, volume_kw: 15 },
      ],
      id_fee_eur_per_kwh: 0.002,
      gate_open: true,
    },
    ...overrides,
  }
}
