import { apiFetch, apiFetchBlob } from '@/lib/api/core'
import { apiStream, type SseFrame } from '@/lib/api/sse'

export type ExperimentStatus = 'queued' | 'running' | 'completed' | 'failed' | 'cancelled'
export type ServiceType = 'forecasting' | 'optimisation'

export type OptimizationScope = 'building' | 'lec' | 'all'

export interface BacktestFold {
  foldIndex: number
  originTimestamp: string | null
  steps: number
  metrics: Record<string, number>
}

export interface BacktestResults {
  mode: string
  stride: number
  horizon: number
  folds: number
  truncated?: boolean
  perFold: BacktestFold[]
  aggregate: Record<string, { mean: number; std: number }>
}

export interface ForecastWindow {
  day: string
  issued_at: string
  horizon_hours: number
  rows: Array<{ timestamp: string; forecasted: number; p10: number | null; p90: number | null; actual: number | null; scored: boolean }>
}

export interface ExperimentResults {
  metrics: Record<string, number>
  chartData?: Array<Record<string, number | string>>
  forecastRows?: Array<Record<string, number | string | null>>
  /** One forecast per test day D, issued before D (40 h: at 09:00 on D−1); only steps on D are scored. */
  forecastWindows?: ForecastWindow[]
  aggregatorChartData?: Array<Record<string, number | string>>
  buildingChartData?: Record<string, Array<Record<string, number | string>>>
  buildingNames?: string[]
  rawOutput?: string
  perAlgorithm?: Record<string, {
    status: string
    kpis: Record<string, number | null | undefined>
    error?: string
    solver?: string
    /** The algorithm these numbers are from, when the chosen one did not finish. */
    ranAlgorithm?: string
    fallbackReason?: string
    inferenceFallback?: boolean
    inferenceFallbackReason?: string
  }>
  forecastConfig?: Record<string, number | string | string[] | null | undefined>
  split?: Record<string, number | string | null | undefined>
  environmentConfig?: Record<string, number | string | null | undefined>
  /** The prices every algorithm of the run got. Runs from before they were shared have none. */
  energyPrices?: { source: 'file' | 'flat'; importEurPerKwh: number; exportEurPerKwh: number }
  backtest?: BacktestResults
  solverStatus?: { status_name?: string; objective?: number; mip_gap?: number } | null
  solverSettings?: Record<string, number | boolean | string | null> | null
  solverEvidence?: {
    objective_decomposition?: {
      total?: number
      recomputed_total?: number
      episodes_objective_sum?: number
      components?: Record<string, number>
    }
    constraints?: Array<{ name: string; status: string; slack: number }>
    per_building_terms?: Record<string, unknown>
  } | null
}

export interface TimeSeriesInput {
  role: 'load' | 'heat' | 'price'
  datasetId: number
  timeColumn: string
  valueColumn: string
}

export interface Experiment {
  id: number
  name: string
  environmentId: number
  environmentName: string
  engineId: string
  engineName: string
  service: ServiceType
  datasetId: number | null
  targetColumn: string | null
  baselineColumn: string | null
  covariateColumns: string[]
  timeSeriesInputs?: TimeSeriesInput[]
  targetRole?: string | null
  forecastTaskId?: number | null
  forecastType?: string | null
  forecastSources?: Record<string, unknown> | null
  algorithmIds: string[]
  kpiIds: string[]
  buildingIds?: number[]
  optimizationScope?: 'building' | 'lec' | 'all' | null
  lecId?: number | null
  weatherSource?: 'off' | 'open_meteo' | 'csv'
  metalearnConfig?: {
    datasetName: string
    buildings: string[]
    /** Real building name -> canned dataset profile (e.g. Building_1). */
    profileMap?: Record<string, string> | null
    randomSeed?: number
    simulationStartTimeStep?: number
    simulationEndTimeStep?: number | null
    episodeTimeSteps?: number
    secondsPerTimeStep?: number
    mipGap?: number | null
    timeLimit?: number
  } | null
  forecastHorizonDays: number
  forecastHorizonSteps?: number | null
  validationWindowDays?: number | null
  modelSelection?: Record<string, string>
  status: ExperimentStatus
  progressPct: number | null
  logs: string[]
  results: ExperimentResults | null
  errorMessage: string | null
  createdAt: string
  completedAt: string | null
  durationSec: number | null
}

export interface Engine {
  id: string
  name: string
  description: string
  licenseStatus: 'licensed' | 'unlicensed' | null
}

export interface Algorithm {
  id: string
  name: string
  description: string
  service: ServiceType
  /** The most buildings that a run with it can have. */
  maxBuildings?: number | null
}

export interface KpiOption {
  id: string
  label: string
}

export interface CreateExperimentPayload {
  name: string
  environmentId: number | null
  engineId: string
  service: ServiceType
  datasetId: number | null
  targetColumn?: string | null
  baselineColumn?: string | null
  covariateColumns?: string[]
  timeSeriesInputs?: TimeSeriesInput[]
  targetRole?: string | null
  algorithmIds: string[]
  kpiIds: string[]
  optimizationScope?: 'building' | 'lec' | 'all' | null
  lecId?: number | null
  buildingIds?: number[]
  forecastHorizonDays?: number
  forecastHorizonSteps?: number
  validationWindowDays?: number
  modelSelection?: Record<string, string>
  weatherSource?: 'off' | 'open_meteo' | 'csv'
  forecastSources?: Record<string, unknown> | null
  forecastSourceExperimentId?: number | null
  metalearnConfig?: {
    datasetName: string
    buildings: string[]
    /** Real building name -> canned dataset profile (e.g. Building_1). */
    profileMap?: Record<string, string> | null
    randomSeed?: number
    simulationStartTimeStep?: number
    simulationEndTimeStep?: number | null
    episodeTimeSteps?: number
    secondsPerTimeStep?: number
    mipGap?: number | null
    gridNominalPower?: number
    timeLimit?: number
    maxEpisodes?: number | null
  } | null
}

// ─── Backend response shapes (snake_case) ────────────────────────────────────


interface ExperimentApiResponse {
  id: number
  name: string
  workspace_id: number
  environment_id: number | null
  engine_id: string
  service: string
  dataset_id: number | null
  target_column?: string | null
  baseline_column?: string | null
  covariate_columns?: string[]
  time_series_inputs?: Array<{
    role: 'load' | 'heat' | 'price'
    dataset_id: number
    time_column: string
    value_column: string
  }>
  target_role?: string | null
  optimization_scope?: string | null
  lec_id?: number | null
  building_ids?: number[]
  weather_source?: string | null
  metalearn_config?: {
    dataset_name: string
    buildings: string[]
    random_seed?: number
    simulation_start_time_step?: number
    simulation_end_time_step?: number | null
    episode_time_steps?: number
    seconds_per_time_step?: number
  } | null
  forecast_type?: string | null
  forecast_sources?: Record<string, unknown> | null
  algorithm_ids: string[]
  kpi_ids: string[]
  forecast_horizon_days: number
  forecast_horizon_steps?: number | null
  validation_window_days?: number | null
  model_selection?: Record<string, string>
  status: string
  progress_pct: number | null
  logs: string[]
  results: ExperimentResults | null
  error_message: string | null
  forecast_source_experiment_id: number | null
  forecast_task_id: number | null
  task_id: string | null
  created_at: string
  started_at: string | null
  completed_at: string | null
  duration_sec: number | null
}


interface EngineApiResponse {
  id: string
  name: string
  description: string
  license_status: string | null
}

interface AlgorithmApiResponse {
  id: string
  name: string
  description: string
  service: string
  max_buildings: number | null
}

// ─── Mappers ──────────────────────────────────────────────────────────────────

/** Short KPI names that older runs stored their values under. */
const KPI_NAMES: Record<string, string> = {
  peak_reduction: 'peak_reduction_pct',
  self_suff: 'self_sufficiency_pct',
  self_consumption: 'self_consumption_pct',
  co2_reduction: 'co2_reduction_kg',
  co2: 'co2_kg',
  grid_import: 'grid_import_kwh',
  grid_export: 'grid_export_kwh',
  pv_generation: 'pv_generation_kwh',
  pv_curtailed: 'pv_curtailed_kwh',
  bess_utilisation: 'bess_utilisation_pct',
  peak_import: 'peak_import_kw',
}
const kpiName = (id: string) => KPI_NAMES[id] ?? id

/** Says of each algorithm that did not finish which one its results are from. */
export function replacedAlgorithms(results: ExperimentResults | null | undefined): string[] {
  return Object.entries(results?.perAlgorithm ?? {}).flatMap(([id, run]) =>
    run.status === 'fallback'
      ? // Older runs do not say which one ran.
        [`${id} did not finish, so its results are from ${run.ranAlgorithm ?? 'another algorithm'}.`]
      : [],
  )
}

/** Whether the energy costs of these runs can be compared: all that have one had the same prices. */
export function haveSameEnergyPrices(experiments: Experiment[]): boolean {
  const prices = experiments.flatMap(({ results }) => (results?.metrics.total_cost_eur == null ? [] : [results.energyPrices]))
  return prices.every(
    (price) =>
      price !== undefined &&
      price.source === prices[0]?.source &&
      price.importEurPerKwh === prices[0].importEurPerKwh &&
      price.exportEurPerKwh === prices[0].exportEurPerKwh,
  )
}

/** Older runs stored their energy cost, or an aggregator's margin, as `cost_saving`. It is no saving, so it is not shown. */
const isKpi = (id: string) => id !== 'cost_saving'

function kpisOf<V>(values: Record<string, V>): Record<string, V> {
  return Object.fromEntries(Object.entries(values).flatMap(([id, value]) => (isKpi(id) ? [[kpiName(id), value]] : [])))
}

function mapToResults(results: ExperimentResults): ExperimentResults {
  return {
    ...results,
    ...(results.metrics && { metrics: kpisOf(results.metrics) }),
    ...(results.perAlgorithm && {
      perAlgorithm: Object.fromEntries(
        Object.entries(results.perAlgorithm).map(([id, result]) => [id, { ...result, kpis: kpisOf(result.kpis ?? {}) }]),
      ),
    }),
  }
}

function mapToExperiment(r: ExperimentApiResponse): Experiment {
  return {
    id: r.id,
    name: r.name,
    environmentId: r.environment_id ?? 0,
    environmentName: r.environment_id != null ? `Environment #${r.environment_id}` : '',
    engineId: r.engine_id,
    engineName: r.engine_id,
    service: r.service as ServiceType,
    datasetId: r.dataset_id,
    targetColumn: r.target_column ?? null,
    baselineColumn: r.baseline_column ?? null,
    covariateColumns: r.covariate_columns ?? [],
    timeSeriesInputs: (r.time_series_inputs ?? []).map(item => ({
      role: item.role,
      datasetId: item.dataset_id,
      timeColumn: item.time_column,
      valueColumn: item.value_column,
    })),
    targetRole: r.target_role ?? null,
    forecastType: r.forecast_type ?? null,
    forecastSources: r.forecast_sources ?? null,
    algorithmIds: r.algorithm_ids,
    kpiIds: [...new Set(r.kpi_ids.filter(isKpi).map(kpiName))],
    buildingIds: r.building_ids ?? [],
    forecastHorizonDays: r.forecast_horizon_days ?? 60,
    forecastTaskId: r.forecast_task_id ?? null,
    forecastHorizonSteps: r.forecast_horizon_steps ?? null,
    validationWindowDays: r.validation_window_days ?? null,
    optimizationScope: (r.optimization_scope as 'building' | 'lec' | 'all' | null) ?? null,
    lecId: r.lec_id ?? null,
    weatherSource: (r.weather_source === 'off' || r.weather_source === 'open_meteo' || r.weather_source === 'csv')
      ? r.weather_source
      : undefined,
    metalearnConfig: r.metalearn_config ? {
      datasetName: r.metalearn_config.dataset_name,
      buildings: r.metalearn_config.buildings,
      randomSeed: r.metalearn_config.random_seed,
      simulationStartTimeStep: r.metalearn_config.simulation_start_time_step,
      simulationEndTimeStep: r.metalearn_config.simulation_end_time_step,
      episodeTimeSteps: r.metalearn_config.episode_time_steps,
      secondsPerTimeStep: r.metalearn_config.seconds_per_time_step,
    } : null,
    modelSelection: r.model_selection ?? {},
    status: r.status as ExperimentStatus,
    progressPct: r.progress_pct,
    logs: r.logs,
    results: r.results && mapToResults(r.results),
    errorMessage: r.error_message ?? null,
    createdAt: r.created_at,
    completedAt: r.completed_at,
    durationSec: r.duration_sec,
  }
}

function mapToEngine(r: EngineApiResponse): Engine {
  return {
    id: r.id,
    name: r.name,
    description: r.description,
    licenseStatus: r.license_status === 'licensed' || r.license_status === 'unlicensed'
      ? r.license_status
      : null,
  }
}

function mapToAlgorithm(r: AlgorithmApiResponse): Algorithm {
  return {
    id: r.id,
    name: r.name,
    description: r.description,
    service: r.service as ServiceType,
    maxBuildings: r.max_buildings,
  }
}

// ─── Static KPI registry (no backend endpoint yet) ───────────────────────────

const STUB_KPIS: Record<ServiceType, KpiOption[]> = {
  forecasting: [
    { id: 'rmse', label: 'RMSE' },
    { id: 'mae',  label: 'MAE'  },
    { id: 'r2',   label: 'R²'   },
    { id: 'mape', label: 'MAPE' },
    { id: 'smape', label: 'sMAPE' },
  ],
  optimisation: [
    { id: 'total_cost_eur',        label: 'Energy Cost (€)'        },
    { id: 'aggregator_margin_eur', label: 'Aggregator Margin (€)'  },
    { id: 'grid_import_kwh',       label: 'Grid Import (kWh)'      },
    { id: 'grid_export_kwh',       label: 'Grid Export (kWh)'      },
    { id: 'pv_generation_kwh',     label: 'PV Generation (kWh)'    },
    { id: 'self_sufficiency_pct',  label: 'Self-sufficiency %'     },
    { id: 'self_consumption_pct',  label: 'Self-consumption %'     },
    { id: 'peak_import_kw',        label: 'Peak Import (kW)'       },
    { id: 'peak_reduction_pct',    label: 'Peak Reduction %'       },
  ],
}

// ─── API functions ────────────────────────────────────────────────────────────

export async function getExperiments(token: string): Promise<Experiment[]> {
  const rows = await apiFetch<ExperimentApiResponse[]>('/api/v1/experiments', { token })
  return rows.map(mapToExperiment)
}

export async function getExperiment(id: number, token: string): Promise<Experiment> {
  const row = await apiFetch<ExperimentApiResponse>(`/api/v1/experiments/${id}`, { token })
  return mapToExperiment(row)
}

export async function getEngines(token: string): Promise<Engine[]> {
  const rows = await apiFetch<EngineApiResponse[]>('/api/v1/engines', { token })
  return rows.map(mapToEngine)
}

export async function getAlgorithms(
  engineId: string,
  service: ServiceType,
  token: string,
): Promise<Algorithm[]> {
  const rows = await apiFetch<AlgorithmApiResponse[]>(
    `/api/v1/engines/${engineId}/algorithms?service=${service}`,
    { token },
  )
  return rows.map(mapToAlgorithm)
}

export interface MetaLearnDatasetSummary {
  name: string
  /** Usable Building_N profile count — the wizard's selection capacity. */
  buildingCount: number
}

export async function getMetaLearnDatasets(token: string): Promise<MetaLearnDatasetSummary[]> {
  const rows = await apiFetch<Array<{ name: string; building_count: number }>>(
    '/api/v1/metalearn/datasets',
    { token },
  )
  return rows.map(r => ({ name: r.name, buildingCount: r.building_count }))
}

export async function getMetaLearnBuildings(
  datasetName: string,
  token: string,
): Promise<string[]> {
  return apiFetch<string[]>(
    `/api/v1/metalearn/datasets/${encodeURIComponent(datasetName)}/buildings`,
    { token },
  )
}

export async function getKpis(service: ServiceType): Promise<KpiOption[]> {
  return [...(STUB_KPIS[service] ?? [])]
}

export async function renameExperiment(id: number, name: string, token: string): Promise<Experiment> {
  const row = await apiFetch<ExperimentApiResponse>(`/api/v1/experiments/${id}`, {
    method: 'PATCH',
    token,
    body: JSON.stringify({ name }),
  })
  return mapToExperiment(row)
}

export async function deleteExperiment(id: number, token: string): Promise<void> {
  await apiFetch<void>(`/api/v1/experiments/${id}`, { method: 'DELETE', token })
}

export async function cloneExperiment(id: number, token: string): Promise<Experiment> {
  const row = await apiFetch<ExperimentApiResponse>(`/api/v1/experiments/${id}/clone`, {
    method: 'POST',
    token,
  })
  return mapToExperiment(row)
}

export interface DriftReport {
  accuracyTrend: Array<{ experimentId: number; createdAt: string; mae: number | null; rmse: number | null }>
  psi: number
  driftVerdict: 'stable' | 'warning' | 'drift'
  message: string
}

export async function getExperimentDrift(id: number, token: string): Promise<DriftReport> {
  return apiFetch<DriftReport>(`/api/v1/experiments/${id}/drift`, { token })
}

export async function exportExperimentResults(
  id: number,
  format: 'json' | 'csv',
  token: string,
): Promise<Blob> {
  return apiFetchBlob(`/api/v1/experiments/${id}/export?format=${format}`, { token })
}
export async function getExperimentResults(
  id: number,
  token: string,
): Promise<ExperimentResults> {
  return mapToResults(await apiFetch<ExperimentResults>(`/api/v1/experiments/${id}/results`, { token }))
}

export function streamExperimentEvents(
  experimentId: number,
  token?: string,
  signal?: AbortSignal,
): Promise<AsyncGenerator<SseFrame>> {
  return apiStream(`/experiments/${experimentId}/stream`, { token, signal })
}

export async function createExperiment(
  payload: CreateExperimentPayload,
  token: string,
): Promise<Experiment> {
  const row = await apiFetch<ExperimentApiResponse>('/api/v1/experiments', {
    method: 'POST',
    token,
    body: JSON.stringify({
      name:                   payload.name,
      environment_id:         payload.environmentId,
      engine_id:              payload.engineId,
      service:                payload.service,
      dataset_id:             payload.datasetId,
      target_column:          payload.targetColumn ?? null,
      baseline_column:        payload.baselineColumn ?? null,
      covariate_columns:      payload.covariateColumns ?? [],
      time_series_inputs:     (payload.timeSeriesInputs ?? []).map(item => ({
        role:         item.role,
        dataset_id:   item.datasetId,
        time_column:  item.timeColumn,
        value_column: item.valueColumn,
      })),
      target_role:            payload.targetRole ?? null,
      algorithm_ids:          payload.algorithmIds,
      kpi_ids:                payload.kpiIds,
      optimization_scope:     payload.optimizationScope ?? null,
      lec_id:                 payload.lecId ?? null,
      building_ids:           payload.buildingIds ?? [],
      forecast_horizon_days:  payload.forecastHorizonDays ?? 60,
      forecast_horizon_steps: payload.forecastHorizonSteps ?? null,
      validation_window_days: payload.validationWindowDays ?? null,
      model_selection:        payload.modelSelection ?? {},
      weather_source:         payload.weatherSource && payload.weatherSource !== 'off'
        ? payload.weatherSource
        : null,
      forecast_sources:       payload.forecastSources ?? null,
      forecast_source_experiment_id: payload.forecastSourceExperimentId ?? null,
      metalearn_config:       payload.metalearnConfig
        ? {
            profile_map: payload.metalearnConfig.profileMap ?? null,
            dataset_name: payload.metalearnConfig.datasetName,
            buildings: payload.metalearnConfig.buildings,
            random_seed: payload.metalearnConfig.randomSeed ?? 42,
            simulation_start_time_step: payload.metalearnConfig.simulationStartTimeStep ?? 0,
            simulation_end_time_step: payload.metalearnConfig.simulationEndTimeStep ?? null,
            episode_time_steps: payload.metalearnConfig.episodeTimeSteps ?? 96,
            seconds_per_time_step: payload.metalearnConfig.secondsPerTimeStep ?? 900,
            grid_nominal_power: payload.metalearnConfig.gridNominalPower ?? 1000.0,
            time_limit: payload.metalearnConfig.timeLimit ?? 200.0,
            max_episodes: payload.metalearnConfig.maxEpisodes ?? null,
            mip_gap: payload.metalearnConfig.mipGap ?? null,
          }
        : null,
    }),
  })
  return mapToExperiment(row)
}
