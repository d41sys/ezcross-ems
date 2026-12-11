import { apiFetch } from '@/lib/api/core'

export type ForecastType =
  | 'electric_demand'
  | 'pv_generation'
  | 'market_price'
  | 'heat_demand'

export type ForecastMetric = 'mae' | 'rmse' | 'smape' | 'wql'

export type HistoricalSource =
  | {
      kind: 'api'
      provider: 'ioe'
      endpoint: string
      startDate: string
      endDate: string
    }
  | {
      kind: 'upload'
      datasetId: number
      startDate: string
      endDate: string
    }

export type SchedulePolicy =
  | { mode: 'run_now' }
  | {
      mode: 'schedule'
      firstRunAt: string
      timezone: string
      repeatEveryDays: number | null
    }

export type OptimizationForecastSources = {
  electricDemandExperimentId?: number
  pvGenerationExperimentId?: number
  marketPriceExperimentId?: number
  heatDemandExperimentId?: number
}

export interface EDAQuality {
  missing_values: number
  duplicates: number
  gaps: number
  constant_columns: string[]
  parse_failures: number
  outliers: number
}

export interface EDACorrelation {
  feature: string
  correlation: number
}

export interface EDAPoint {
  timestamp: string
  value: number | null
}

export interface EDAProfile {
  row_count: number
  series_count: number
  resolution: string
  duration: string
  time_coverage: {
    start: string | null
    end: string | null
    span_hours: number
    /** Every source timestamp carried a UTC offset; absent on profiles stored before this field existed */
    tz_aware?: boolean | null
  }
  missing_percentage: number
  duplicate_timestamps: number
  outlier_count: number
  daily_seasonality: boolean
  weekly_seasonality: boolean
  detected_seasonality: string[]
  quality: EDAQuality
  correlations: EDACorrelation[]
  line_chart: EDAPoint[]
  /** Columns the profile resolved (auto-detected when the request left them empty). Absent on older profiles. */
  target_column?: string
  timestamp_column?: string
  /** Numeric, non-timestamp columns that can be forecast. */
  numeric_columns?: string[]
  /** One row per calendar day across the whole span; days without values carry nulls. */
  daily_overview?: EDADailyPoint[]
  analysis?: EDAAnalysis | null
}

export interface EDADailyPoint {
  date: string
  mean: number | null
  min: number | null
  max: number | null
}

/** Standard forecasting EDA computed by the backend profile (see `services/calculations/forecast_eda.py`). */
export interface EDAAnalysis {
  summary: {
    count: number
    mean: number
    std: number
    min: number
    p05: number
    p25: number
    p50: number
    p75: number
    p95: number
    max: number
    /** Share of exact-zero values, 0–1. */
    zero_share: number
    negative_count: number
  }
  /** 30 bins: `edges` has one more entry than `counts`. */
  histogram: { edges: number[]; counts: number[] }
  hourly_profile: { hour: number; weekday_mean: number | null; weekend_mean: number | null; p10: number | null; p90: number | null }[]
  /** 7 × 24 cells, weekday 0 = Monday. */
  weekly_heatmap: { weekday: number; hour: number; mean: number | null }[]
  acf: { lag_hours: number; value: number }[]
  gaps: { count: number; longest: { start: string; end: string; hours: number }[] }
  outliers: { count: number; low_bound: number; high_bound: number; samples: { timestamp: string; value: number }[] }
}

/** Native-resolution rows of one calendar day of the task's target series. */
export interface ForecastSeriesDay {
  date: string
  points: EDAPoint[]
  prev_date: string | null
  next_date: string | null
  first_date: string
  last_date: string
}

export interface ForecastModelParam {
  key: string
  label: string
  type: 'int' | 'float' | 'select'
  default: number | string
  min: number | null
  max: number | null
  step: number | null
  options: { value: string; label: string }[] | null
  description: string
}

export interface ForecastModelInfo {
  id: string
  engine_id: string
  name: string
  description: string
  available: boolean
  unavailable_reason: string | null
  supports_quantiles: boolean
  lookback: { default_days: number | null; min_days: number; max_days: number; editable: boolean } | null
  params: ForecastModelParam[]
  /** Dataset columns a pretrained artifact was trained on and cannot run without; empty for other models. */
  required_covariates: string[]
  /** Inclusive `YYYY-MM-DD` dates a pretrained artifact was fitted on, when recorded. */
  training_period: { start: string; end: string } | null
}

export interface ForecastModelCatalog {
  engines: { id: string; name: string; description: string }[]
  models: ForecastModelInfo[]
  auto: { candidates: string[] }
}

/** One run of a forecast task, as listed for the run comparison table. */
export interface ForecastTaskRun {
  experiment_id: number
  name: string
  status: string
  progress_pct: number | null
  created_at: string
  completed_at: string | null
  duration_sec: number | null
  error_message: string | null
  model_id: string
  model_label: string
  /** The model that actually produced the forecast (auto winner, or the fallback). */
  chosen_model_id: string | null
  fallback_reason: string | null
  primary_metric: string | null
  metrics: Partial<Record<ForecastMetric, number>> | null
  /** Effective parameters that tell two runs of one model apart ("Daily (24 h) · 90 d lookback"). */
  settings?: string | null
  /** Forecast type of the task when this run started (the comparison filters by it). */
  forecast_type?: ForecastType | null
  /** What the metrics were scored on; only runs that agree on all four are rankable. */
  dataset_id?: number | null
  target_column?: string | null
  horizon_hours?: number | null
  validation_days?: number | null
  /** Chosen test range (inclusive dates); absent = the trailing `validation_days`. */
  test_start?: string | null
  test_end?: string | null
  /** Model vs the dataset's nomination on the same scored hours; absent when the data has none. */
  baseline?: ForecastBaselineSummary | null
}

export interface ForecastBaselineSummary {
  column: string | null
  rows: number
  model_mae: number
  baseline_mae: number
  /** Model MAE minus nomination MAE; negative = model better. */
  mae_delta: number
  /** 95 % weekly block-bootstrap interval of `mae_delta`. */
  mae_delta_ci95: [number, number]
  significant: boolean
}

export interface ForecastTask {
  id: number
  workspace_id: number | null
  owner_id: number
  name: string
  forecast_type: ForecastType
  historical_source: Record<string, unknown>
  start_date: string | null
  end_date: string | null
  dataset_id: number | null
  target_column: string | null
  timestamp_column: string | null
  series_id_column: string | null
  column_mappings: Record<string, unknown>
  eda_profile: EDAProfile | null
  dataset_fingerprint: string | null
  use_multivariate: boolean
  covariate_provider: string | null
  covariate_provider_config: Record<string, unknown>
  feature_pack: string | null
  selected_covariates: string[]
  model_id: string
  metrics: ForecastMetric[]
  primary_metric: ForecastMetric | null
  advanced_config: {
    engine_id?: string
    horizon_hours?: number
    quantiles?: number[]
    /** Most recent training days used to fit; null = all history. */
    lookback_days?: number | null
    model_params?: Record<string, number | string>
    validation_days?: number
    rolling_backtest_windows?: number
    rolling_stride?: number
    [key: string]: unknown
  }
  latest_experiment_id: number | null
  latest_experiment?: {
    id: number
    status: string
    results: Record<string, unknown> | null
    completed_at: string | null
    started_at: string | null
    metrics?: Record<string, number> | null
    valid_through?: string | null
  } | null
  schedule_policy: SchedulePolicy | null
  created_at: string
  updated_at: string
}

export interface ForecastTaskCreatePayload {
  name: string
  forecastType: ForecastType
  workspaceId?: number
  historicalSource?: Record<string, unknown>
  startDate?: string
  endDate?: string
  datasetId?: number
  targetColumn?: string
  timestampColumn?: string
  seriesIdColumn?: string
  columnMappings?: Record<string, unknown>
  useMultivariate?: boolean
  covariateProvider?: string
  covariateProviderConfig?: Record<string, unknown>
  featurePack?: string
  selectedCovariates?: string[]
  modelId?: string
  metrics?: ForecastMetric[]
  primaryMetric?: ForecastMetric
  advancedConfig?: Record<string, unknown>
  schedulePolicy?: SchedulePolicy
}

export interface ForecastTaskUpdatePayload {
  name?: string
  forecastType?: ForecastType
  workspaceId?: number
  historicalSource?: Record<string, unknown>
  startDate?: string
  endDate?: string
  datasetId?: number
  targetColumn?: string
  timestampColumn?: string
  seriesIdColumn?: string
  columnMappings?: Record<string, unknown>
  edaProfile?: EDAProfile
  datasetFingerprint?: string
  useMultivariate?: boolean
  covariateProvider?: string
  covariateProviderConfig?: Record<string, unknown>
  featurePack?: string
  selectedCovariates?: string[]
  modelId?: string
  metrics?: ForecastMetric[]
  primaryMetric?: ForecastMetric
  advancedConfig?: Record<string, unknown>
  schedulePolicy?: SchedulePolicy
}

function toBackendCreate(p: ForecastTaskCreatePayload): Record<string, unknown> {
  return {
    name: p.name,
    forecast_type: p.forecastType,
    workspace_id: p.workspaceId,
    historical_source: p.historicalSource || {},
    start_date: p.startDate,
    end_date: p.endDate,
    dataset_id: p.datasetId,
    target_column: p.targetColumn,
    timestamp_column: p.timestampColumn,
    series_id_column: p.seriesIdColumn,
    column_mappings: p.columnMappings || {},
    use_multivariate: Boolean(p.useMultivariate),
    covariate_provider: p.covariateProvider,
    covariate_provider_config: p.covariateProviderConfig || {},
    feature_pack: p.featurePack,
    selected_covariates: p.selectedCovariates || [],
    model_id: p.modelId || 'auto',
    metrics: p.metrics || [],
    primary_metric: p.primaryMetric,
    advanced_config: p.advancedConfig || {},
    schedule_policy: p.schedulePolicy,
  }
}

function toBackendUpdate(p: ForecastTaskUpdatePayload): Record<string, unknown> {
  const out: Record<string, unknown> = {}
  if (p.name !== undefined) out.name = p.name
  if (p.forecastType !== undefined) out.forecast_type = p.forecastType
  if (p.workspaceId !== undefined) out.workspace_id = p.workspaceId
  if (p.historicalSource !== undefined) out.historical_source = p.historicalSource
  if (p.startDate !== undefined) out.start_date = p.startDate
  if (p.endDate !== undefined) out.end_date = p.endDate
  if (p.datasetId !== undefined) out.dataset_id = p.datasetId
  if (p.targetColumn !== undefined) out.target_column = p.targetColumn
  if (p.timestampColumn !== undefined) out.timestamp_column = p.timestampColumn
  if (p.seriesIdColumn !== undefined) out.series_id_column = p.seriesIdColumn
  if (p.columnMappings !== undefined) out.column_mappings = p.columnMappings
  if (p.edaProfile !== undefined) out.eda_profile = p.edaProfile
  if (p.datasetFingerprint !== undefined) out.dataset_fingerprint = p.datasetFingerprint
  if (p.useMultivariate !== undefined) out.use_multivariate = p.useMultivariate
  if (p.covariateProvider !== undefined) out.covariate_provider = p.covariateProvider
  if (p.covariateProviderConfig !== undefined) out.covariate_provider_config = p.covariateProviderConfig
  if (p.featurePack !== undefined) out.feature_pack = p.featurePack
  if (p.selectedCovariates !== undefined) out.selected_covariates = p.selectedCovariates
  if (p.modelId !== undefined) out.model_id = p.modelId
  if (p.metrics !== undefined) out.metrics = p.metrics
  if (p.primaryMetric !== undefined) out.primary_metric = p.primaryMetric
  if (p.advancedConfig !== undefined) out.advanced_config = p.advancedConfig
  if (p.schedulePolicy !== undefined) out.schedule_policy = p.schedulePolicy
  return out
}

function normalizeSchedulePolicy(value: unknown): SchedulePolicy | null {
  if (!value || typeof value !== 'object') return null
  const policy = value as Record<string, unknown>
  if (policy.mode === 'run_now') return { mode: 'run_now' }
  if (policy.mode !== 'schedule') return null

  const firstRunAt =
    typeof policy.firstRunAt === 'string'
      ? policy.firstRunAt
      : typeof policy.first_run_at === 'string'
        ? policy.first_run_at
        : null
  const timezone = typeof policy.timezone === 'string' ? policy.timezone : null
  const repeatEveryDays =
    typeof policy.repeatEveryDays === 'number'
      ? policy.repeatEveryDays
      : typeof policy.repeat_every_days === 'number'
        ? policy.repeat_every_days
        : null

  if (!firstRunAt || !timezone) return null
  return { mode: 'schedule', firstRunAt, timezone, repeatEveryDays }
}

function normalizeForecastTask(task: ForecastTask): ForecastTask {
  return {
    ...task,
    schedule_policy: normalizeSchedulePolicy(task.schedule_policy),
  }
}

export async function listForecastTasks(
  workspaceId?: number,
  token?: string,
): Promise<ForecastTask[]> {
  const query =
    workspaceId !== undefined ? `?workspace_id=${encodeURIComponent(String(workspaceId))}` : ''
  const rows = await apiFetch<ForecastTask[]>(`/forecast-tasks${query}`, { token })
  return rows.map(normalizeForecastTask)
}

export async function getForecastTask(
  taskId: number,
  token?: string,
): Promise<ForecastTask> {
  const row = await apiFetch<ForecastTask>(`/forecast-tasks/${taskId}`, { token })
  return normalizeForecastTask(row)
}

export async function createForecastTask(
  payload: ForecastTaskCreatePayload,
  token?: string,
): Promise<ForecastTask> {
  const row = await apiFetch<ForecastTask>('/forecast-tasks', {
    method: 'POST',
    body: JSON.stringify(toBackendCreate(payload)),
    token,
  })
  return normalizeForecastTask(row)
}

export async function updateForecastTask(
  taskId: number,
  payload: ForecastTaskUpdatePayload,
  token?: string,
): Promise<ForecastTask> {
  const row = await apiFetch<ForecastTask>(`/forecast-tasks/${taskId}`, {
    method: 'PATCH',
    body: JSON.stringify(toBackendUpdate(payload)),
    token,
  })
  return normalizeForecastTask(row)
}

export async function deleteForecastTask(
  taskId: number,
  token?: string,
): Promise<void> {
  return apiFetch<void>(`/forecast-tasks/${taskId}`, {
    method: 'DELETE',
    token,
  })
}

export async function crawlHistoricalData(
  taskId: number,
  req: { provider?: string; endpoint: string; startDate: string; endDate: string },
  token?: string,
): Promise<{ dataset_id: number; status: string; eda_profile: EDAProfile }> {
  return apiFetch<{ dataset_id: number; status: string; eda_profile: EDAProfile }>(
    `/forecast-tasks/${taskId}/historical-data/crawl`,
    {
      method: 'POST',
      body: JSON.stringify({
        provider: req.provider || 'ioe',
        endpoint: req.endpoint,
        start_date: req.startDate,
        end_date: req.endDate,
      }),
      token,
    },
  )
}

export async function profileForecastTask(
  taskId: number,
  req?: {
    datasetId?: number
    targetColumn?: string
    timestampColumn?: string
    seriesIdColumn?: string
    startDate?: string
    endDate?: string
  },
  token?: string,
): Promise<EDAProfile> {
  return apiFetch<EDAProfile>(`/forecast-tasks/${taskId}/profile`, {
    method: 'POST',
    body: JSON.stringify({
      dataset_id: req?.datasetId,
      target_column: req?.targetColumn,
      timestamp_column: req?.timestampColumn,
      series_id_column: req?.seriesIdColumn,
      start_date: req?.startDate,
      end_date: req?.endDate,
    }),
    token,
  })
}

/** Open-Meteo weather model the crawl reads (KNMI Harmonie, DWD ICON, ECMWF IFS). */
export type WeatherModel = 'knmi_seamless' | 'icon_seamless' | 'ecmwf_ifs025'

/** What one crawled covariate looked like over the horizon. */
export interface CrawledFeatureSummary {
  feature: string
  variable: string
  min: number | null
  mean: number | null
  max: number | null
}

/** Result of `POST /forecast-tasks/{id}/forecast-data/crawl`. */
export interface ForecastDataCrawl {
  provider: string
  model: WeatherModel | null
  horizon_hours: number
  latitude: number
  longitude: number
  /** Requested features; `unsupported_features` are those the provider cannot forecast. */
  features: string[]
  unsupported_features: string[]
  recommended_features: string[]
  covered: boolean
  valid_through: string | null
  available_features: string[]
  rows: number
  start: string | null
  end: string | null
  summary: CrawledFeatureSummary[]
  reason?: string
}

export async function crawlForecastData(
  taskId: number,
  req: {
    provider?: string
    model?: WeatherModel
    latitude?: number
    longitude?: number
    horizonHours?: number
    /** Weather covariates to crawl; omitted = every provider-backed one. */
    features?: string[]
  },
  token?: string,
): Promise<ForecastDataCrawl> {
  return apiFetch<ForecastDataCrawl>(`/forecast-tasks/${taskId}/forecast-data/crawl`, {
    method: 'POST',
    body: JSON.stringify({
      provider: req.provider || 'open_meteo',
      model: req.model,
      latitude: req.latitude,
      longitude: req.longitude,
      horizon_hours: req.horizonHours || 24,
      features: req.features,
    }),
    token,
  })
}

export async function runForecastTask(
  taskId: number,
  token?: string,
): Promise<{
  experiment_id: number
  status: string
  name: string
  results: Record<string, unknown>
}> {
  return apiFetch<{
    experiment_id: number
    status: string
    name: string
    results: Record<string, unknown>
  }>(`/forecast-tasks/${taskId}/run`, {
    method: 'POST',
    token,
  })
}

export async function scheduleForecastTask(
  taskId: number,
  req: {
    firstRunAt: string
    timezone: string
    repeatEveryDays?: number | null
  },
  token?: string,
): Promise<{
  schedule_id: number
  name: string
  enabled: boolean
  next_run_at: string | null
  timezone: string
  interval_seconds: number | null
}> {
  return apiFetch<{
    schedule_id: number
    name: string
    enabled: boolean
    next_run_at: string | null
    timezone: string
    interval_seconds: number | null
  }>(`/forecast-tasks/${taskId}/schedule`, {
    method: 'PUT',
    body: JSON.stringify({
      first_run_at: req.firstRunAt,
      timezone: req.timezone,
      repeat_every_days: req.repeatEveryDays,
    }),
    token,
  })
}

export async function deleteForecastTaskSchedule(
  taskId: number,
  token?: string,
): Promise<void> {
  return apiFetch<void>(`/forecast-tasks/${taskId}/schedule`, {
    method: 'DELETE',
    token,
  })
}

export async function getForecastSeries(taskId: number, date: string | null, token?: string): Promise<ForecastSeriesDay> {
  const query = date ? `?date=${encodeURIComponent(date)}` : ''
  return apiFetch<ForecastSeriesDay>(`/forecast-tasks/${taskId}/series${query}`, { token })
}

export async function getForecastModelCatalog(forecastType: ForecastType, token?: string): Promise<ForecastModelCatalog> {
  return apiFetch<ForecastModelCatalog>(
    `/forecast-tasks/model-catalog?forecast_type=${encodeURIComponent(forecastType)}`,
    { token },
  )
}

export async function listForecastTaskRuns(taskId: number, token?: string): Promise<ForecastTaskRun[]> {
  return apiFetch<ForecastTaskRun[]>(`/forecast-tasks/${taskId}/runs`, { token })
}
