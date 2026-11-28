import type { ExplanationArtifact, ExplanationBlock, ExplanationSelection } from '@/types/explanation-artifact'
import type { ExperimentResults } from '@/lib/api/experiments'
import { MOCK_PENDING, type MockApi } from '../../../.storybook/harness'
import { createSelection } from '@/lib/explanation-selection'
import type { DispatchPoint } from '../dispatch-chart'

/**
 * Deterministic explanation fixtures for an NL energy community
 * ("Eemnes Zonnedorp": 420 households, 480 kWp PV, 250 kWh BESS).
 * Forecast experiment 42 → artifact 901, optimisation experiment 43 → artifact 902.
 */

export const FORECAST_EXPERIMENT_ID = 42
export const OPTIMISATION_EXPERIMENT_ID = 43

export const forecastArtifact: ExplanationArtifact = {
  id: 901,
  experiment_id: FORECAST_EXPERIMENT_ID,
  workspace_id: 1,
  version: 3,
  workload: 'forecasting',
  target: 'community_load_kw',
  scope: 'global',
  provider: 'lightgbm-shap',
  method_version: 'shap-0.46 · tree-path',
  status: 'ready',
  quality_summary: {
    mae: { value: 14.82, direction: 'lower_is_better' },
    rmse: { value: 19.37, direction: 'lower_is_better' },
    coverage_p10_p90: { value: 0.83, direction: 'higher_is_better' },
  },
  error: null,
  created_at: '2026-09-18T08:30:00Z',
}

export const optimisationArtifact: ExplanationArtifact = {
  ...forecastArtifact,
  id: 902,
  experiment_id: OPTIMISATION_EXPERIMENT_ID,
  version: 1,
  workload: 'optimisation',
  target: 'total_cost_eur',
  provider: 'highs-milp',
  method_version: 'objective-decomposition-v2',
  quality_summary: null,
}

export const queuedArtifact: ExplanationArtifact = { ...forecastArtifact, id: 903, status: 'computing', quality_summary: null }
export const failedArtifact: ExplanationArtifact = {
  ...forecastArtifact,
  id: 904,
  status: 'failed',
  quality_summary: null,
  error: 'SHAP explainer timed out after 600 s',
}

export const forecastSelection: ExplanationSelection = createSelection({ mode: 'expert', scope: 'drivers', target: 'community_load_kw' })
export const guidedSelection: ExplanationSelection = createSelection({ mode: 'guided', scope: 'drivers' })

let blockSeq = 0

function block(artifactId: number, blockId: string, kind: string, units: string, inline: Record<string, unknown>, provenance: Record<string, unknown> = {}): ExplanationBlock {
  return {
    id: artifactId * 100 + ++blockSeq,
    artifact_id: artifactId,
    block_id: blockId,
    kind,
    method: kind === 'driver_ranking' ? 'mean |SHAP|' : kind === 'residuals' ? 'holdout residuals' : kind === 'uncertainty' ? 'quantile regression' : 'solver introspection',
    target: artifactId === 902 ? 'total_cost_eur' : 'community_load_kw',
    units,
    scope: 'global',
    inline_payload: inline,
    payload_ref: null,
    quality: null,
    provenance,
  }
}

/* ── Forecasting blocks ────────────────────────────────────────────────── */

const FEATURES = [
  { feature: 'temperature_2m', importance: 0.612 },
  { feature: 'hour_of_day', importance: 0.547 },
  { feature: 'lag_24h_load', importance: 0.488 },
  { feature: 'irradiance_ghi', importance: 0.371 },
  { feature: 'day_ahead_price', importance: 0.214 },
  { feature: 'is_weekend', importance: 0.163 },
  { feature: 'wind_speed_10m', importance: 0.071 },
]

const driverRankingBlock = block(901, 'driver_ranking', 'driver_ranking', 'mean |SHAP| (kW)', {
  features: FEATURES,
  association_note: 'Mean absolute SHAP value per covariate across the 7-day validation window (168 hourly steps).',
})

const VALIDATION_START = Date.UTC(2026, 5, 8) // Mon 8 June 2026
const residualSeries = Array.from({ length: 168 }, (_, i) => {
  const hour = i % 24
  const day = Math.floor(i / 24)
  const actual = Math.round((260 + 90 * Math.sin((Math.PI * (hour - 6)) / 12) + 70 * Math.exp(-((hour - 19) ** 2) / 6) - (day >= 5 ? 35 : 0)) * 10) / 10
  const error = Math.round((12 * Math.sin(i * 0.7) + 9 * Math.cos(i * 0.23) + (hour === 19 && day === 4 ? 48 : 0)) * 100) / 100
  // Reference (operator nomination) forecast: misses the evening peak by more than the model.
  const baselineError = Math.round((18 * Math.cos(i * 0.5) + (hour >= 17 && hour <= 20 ? 22 : 0)) * 100) / 100
  return {
    // Real runs label rows `D1 00:00`; the ISO `timestamp` is what calendar cohorts read.
    t: `D${day + 1} ${String(hour).padStart(2, '0')}:00`,
    timestamp: new Date(VALIDATION_START + i * 3_600_000).toISOString().slice(0, 19),
    hour,
    day: day + 1,
    actual,
    forecasted: Math.round((actual + error) * 10) / 10,
    baseline: Math.round((actual + baselineError) * 10) / 10,
    error,
  }
})

const mae = (errors: number[]) => errors.reduce((s, e) => s + Math.abs(e), 0) / errors.length
const rmse = (errors: number[]) => Math.sqrt(errors.reduce((s, e) => s + e * e, 0) / errors.length)
const modelErrors = residualSeries.map(r => r.error)
const baselineErrors = residualSeries.map(r => r.baseline - r.actual)

export const residualsBlock = block(
  901,
  'residuals',
  'residuals',
  'kW',
  {
    series: residualSeries,
    summary: { mae: 14.82, rmse: 19.37, mean_error: -1.12, max_abs_error: 66.4 },
    by_hour: Array.from({ length: 24 }, (_, h) => {
      const errors = residualSeries.filter(r => r.hour === h).map(r => r.error)
      return { hour: h, mae: Math.round(mae(errors) * 100) / 100, mean_error: 0 }
    }),
    baseline: {
      rows: 168,
      model_mae: Math.round(mae(modelErrors) * 100) / 100,
      baseline_mae: Math.round(mae(baselineErrors) * 100) / 100,
      model_rmse: Math.round(rmse(modelErrors) * 100) / 100,
      baseline_rmse: Math.round(rmse(baselineErrors) * 100) / 100,
      mae_skill: Math.round((1 - mae(modelErrors) / mae(baselineErrors)) * 1000) / 1000,
    },
  },
  { validationRows: 168 },
)

/** Older artifacts: rows carry only the `D1 00:00` label, no calendar timestamp. */
export const undatedResidualsBlock: ExplanationBlock = {
  ...residualsBlock,
  inline_payload: {
    ...residualsBlock.inline_payload,
    series: residualSeries.map(({ timestamp: _timestamp, ...row }) => row),
  },
}

const sensitivityBlock = block(901, 'sensitivity', 'sensitivity', 'kW', {
  features: [
    { feature: 'temperature_2m', slope: -6.4, std: 4.1, effect_per_std: -26.24, correlation: -0.61, n: 168 },
    { feature: 'irradiance_ghi', slope: -0.052, std: 212.5, effect_per_std: -11.05, correlation: -0.37, n: 168 },
    { feature: 'day_ahead_price', slope: -0.18, std: 21.3, effect_per_std: -3.83, correlation: -0.21, n: 168 },
  ],
  note: 'Least-squares slope of the observed target on each covariate over the validation window.',
})

const uncertaintyBlock = block(901, 'uncertainty', 'uncertainty', 'kW', {
  series: residualSeries.map(r => ({
    t: r.t,
    p10: Math.round((r.forecasted - 24 - 6 * Math.sin(r.hour / 4)) * 10) / 10,
    p50: r.forecasted,
    p90: Math.round((r.forecasted + 26 + 6 * Math.cos(r.hour / 4)) * 10) / 10,
    actual: r.actual,
  })),
  summary: { mean_interval_width: 51.6, coverage_p10_p90: 0.83 },
})

const featureTimeBlock = block(901, 'feature_time_attribution', 'feature_time_attribution', 'correlation', {
  features: FEATURES.slice(0, 6).map(f => f.feature),
  hours: Array.from({ length: 24 }, (_, h) => h),
  matrix: FEATURES.slice(0, 6).map((f, fi) =>
    Array.from({ length: 24 }, (_, h) => Math.round(f.importance * (0.55 + 0.45 * Math.sin((Math.PI * (h - 4 - fi * 2)) / 12)) * 1000) / 1000),
  ),
  association_note: 'Pearson correlation per hour-of-day between each covariate and community load.',
})

/* ── Optimisation blocks ───────────────────────────────────────────────── */

const objectiveBlock = block(
  902,
  'objective_decomposition',
  'objective_decomposition',
  'EUR',
  {
    components: {
      grid_import_energy: 1842.37,
      network_tariff_peak: 612.5,
      bess_degradation: 148.9,
      'De Kolk import margin': 96.4,
      'De Kolk export margin': 41.2,
      'Sportpark export margin': 58.75,
      pv_export_revenue: -523.8,
    },
    total: 2276.32,
    recomputed_total: 2276.32,
  },
  { status_name: 'Optimal', mip_gap: 0.00042 },
)

const constraintsBlock = block(902, 'constraint_activity', 'constraint_activity', 'kWh', {
  constraints: [
    { name: 'grid_connection_limit_400kW', status: 'binding', slack: 0 },
    { name: 'bess_soc_max_250kWh', status: 'binding', slack: 0.004 },
    { name: 'bess_soc_min_25kWh', status: 'active', slack: 12.6 },
    { name: 'heat_pump_comfort_band', status: 'active', slack: 38.2 },
    { name: 'transformer_thermal_630kVA', status: 'slack', slack: 184.5 },
    { name: 'export_cap_250kW', status: 'slack', slack: 96.1 },
  ],
})

/* ── Dispatch & experiment ─────────────────────────────────────────────── */

export const dispatchDay: DispatchPoint[] = Array.from({ length: 24 }, (_, h) => {
  const demand = Math.round((210 + 80 * Math.sin((Math.PI * (h - 6)) / 12) + 90 * Math.exp(-((h - 19) ** 2) / 5)) * 10) / 10
  const pv = h < 6 || h > 20 ? 0 : Math.round(360 * Math.sin((Math.PI * (h - 6)) / 14) * 10) / 10
  const battery = h >= 10 && h <= 14 ? -Math.min(60, Math.max(0, pv - demand)) : h >= 18 && h <= 21 ? 55 : 0
  return {
    t: `${String(h).padStart(2, '0')}:00`,
    demand,
    pv,
    gridImport: Math.max(0, Math.round((demand - pv - battery) * 10) / 10),
    battery: Math.round(battery * 10) / 10,
  }
})

const results: ExperimentResults = {
  metrics: { total_cost_eur: 2276.32, self_consumption_pct: 71.4 },
  rawOutput: 'HiGHS 1.7.2 — Optimal, objective 2276.32 EUR, MIP gap 4.2e-4',
  chartData: dispatchDay.map(d => ({ t: d.t, demand: d.demand, pv: d.pv, gridImport: d.gridImport, battery: d.battery })),
}

function experimentResponse(id: number, service: string) {
  return {
    id,
    name: service === 'optimization' ? 'Eemnes — day-ahead BESS schedule' : 'Eemnes — 7-day load forecast',
    workspace_id: 1,
    environment_id: 7,
    engine_id: service === 'optimization' ? 'highs' : 'lightgbm',
    service,
    dataset_id: 12,
    algorithm_ids: [],
    kpi_ids: [],
    forecast_horizon_days: 7,
    status: 'completed',
    progress_pct: 100,
    logs: [],
    results,
    error_message: null,
    forecast_source_experiment_id: null,
    forecast_task_id: null,
    task_id: null,
    created_at: '2026-09-18T08:00:00Z',
    started_at: '2026-09-18T08:00:05Z',
    completed_at: '2026-09-18T08:12:41Z',
    duration_sec: 756,
  }
}

/* ── Mock API maps ─────────────────────────────────────────────────────── */

export const forecastMockApi: MockApi = {
  '/explanation-artifacts/901/blocks/driver_ranking': driverRankingBlock,
  '/explanation-artifacts/901/blocks/residuals': residualsBlock,
  '/explanation-artifacts/901/blocks/uncertainty': uncertaintyBlock,
  '/explanation-artifacts/901/blocks/feature_time_attribution': featureTimeBlock,
  '/explanation-artifacts/901/blocks/sensitivity': sensitivityBlock,
  [`/api/v1/experiments/${FORECAST_EXPERIMENT_ID}/explanations`]: { artifact_id: 901, status: 'queued', version: 4 },
  [`/api/v1/experiments/${FORECAST_EXPERIMENT_ID}`]: experimentResponse(FORECAST_EXPERIMENT_ID, 'forecasting'),
}

export const optimisationMockApi: MockApi = {
  '/explanation-artifacts/902/blocks/objective_decomposition': objectiveBlock,
  '/explanation-artifacts/902/blocks/constraint_activity': constraintsBlock,
  [`/api/v1/experiments/${OPTIMISATION_EXPERIMENT_ID}/explanations`]: { artifact_id: 902, status: 'queued', version: 2 },
  [`/api/v1/experiments/${OPTIMISATION_EXPERIMENT_ID}`]: experimentResponse(OPTIMISATION_EXPERIMENT_ID, 'optimization'),
}


/**
 * Same keys as `map`, every endpoint answering HTTP 500. Story parameters deep-merge with the meta
 * map, so overrides reuse its keys and use function values (functions replace instead of merging).
 */
export function failAll(map: MockApi): MockApi {
  return Object.fromEntries(Object.keys(map).map(key => [key, () => ({ status: 500, body: { detail: 'Internal server error' } })]))
}

export const forecastBlocks: ExplanationBlock[] = [driverRankingBlock, residualsBlock, uncertaintyBlock, featureTimeBlock, sensitivityBlock]
export const optimisationBlocks: ExplanationBlock[] = [objectiveBlock, constraintsBlock]

/* ── Side-by-side module states ────────────────────────────────────────── */

/**
 * One artifact id per state, so the Overview renders empty / error / loading modules next to the
 * populated ones under a single `mockApi` map (blocks are fetched by artifact id).
 */
export const emptyForecastArtifact: ExplanationArtifact = { ...forecastArtifact, id: 911 }
export const errorForecastArtifact: ExplanationArtifact = { ...forecastArtifact, id: 912 }
export const loadingForecastArtifact: ExplanationArtifact = { ...forecastArtifact, id: 913 }
/** Dataset without a reference (baseline) forecast column: `residuals.baseline` is null. */
export const noBaselineForecastArtifact: ExplanationArtifact = { ...forecastArtifact, id: 914 }
export const emptyOptimisationArtifact: ExplanationArtifact = { ...optimisationArtifact, id: 921 }
export const errorOptimisationArtifact: ExplanationArtifact = { ...optimisationArtifact, id: 922 }
export const loadingOptimisationArtifact: ExplanationArtifact = { ...optimisationArtifact, id: 923 }
/** Per-term sum no longer matches the solver objective (drift €14.75). */
export const driftOptimisationArtifact: ExplanationArtifact = { ...optimisationArtifact, id: 924 }

const serverError = () => ({ status: 500, body: { detail: 'Internal server error' } })

export const stateMockApi: MockApi = {
  '/explanation-artifacts/911/blocks/driver_ranking': { ...driverRankingBlock, inline_payload: { features: [] } },
  '/explanation-artifacts/911/blocks/feature_time_attribution': { ...featureTimeBlock, inline_payload: { features: [], matrix: [] } },
  '/explanation-artifacts/911/blocks/residuals': { ...residualsBlock, inline_payload: { series: [], summary: {} } },
  '/explanation-artifacts/911/blocks/uncertainty': { status: 404, body: { detail: 'Not found' } },
  '/explanation-artifacts/911/blocks/sensitivity': { ...sensitivityBlock, inline_payload: { features: [] } },
  '/explanation-artifacts/914/blocks/residuals': { ...residualsBlock, inline_payload: { ...residualsBlock.inline_payload, baseline: null } },
  '/explanation-artifacts/914/blocks/driver_ranking': driverRankingBlock,
  '/explanation-artifacts/914/blocks/uncertainty': uncertaintyBlock,
  '/explanation-artifacts/914/blocks/feature_time_attribution': featureTimeBlock,
  '/explanation-artifacts/914/blocks/sensitivity': sensitivityBlock,
  '/explanation-artifacts/921/blocks/objective_decomposition': { ...objectiveBlock, inline_payload: { components: {}, total: 0 } },
  '/explanation-artifacts/921/blocks/constraint_activity': { ...constraintsBlock, inline_payload: { constraints: [] } },
  '/explanation-artifacts/924/blocks/objective_decomposition': {
    ...objectiveBlock,
    inline_payload: { ...objectiveBlock.inline_payload, recomputed_total: 2291.07 },
  },
  '/explanation-artifacts/924/blocks/constraint_activity': constraintsBlock,
  '/explanation-artifacts/912/': serverError,
  '/explanation-artifacts/922/': serverError,
  '/explanation-artifacts/913/': MOCK_PENDING,
  '/explanation-artifacts/923/': MOCK_PENDING,
}
