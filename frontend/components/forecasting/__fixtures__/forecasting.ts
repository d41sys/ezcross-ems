import type { TaskLeaderboardResponse } from '@/lib/api/champion-challenger'
import type { Dataset } from '@/lib/api/datasets'
import type { DriftReport, Experiment, ExperimentResults } from '@/lib/api/experiments'
import type { EDAProfile, ForecastDataCrawl, ForecastModelCatalog, ForecastSeriesDay, ForecastTask, ForecastTaskRun } from '@/lib/api/forecast-tasks'

/* Deterministic forecasting fixtures: NL/SE/BE communities, hourly series
 * built from sin/cos so every render is identical. */

const pad = (n: number) => String(n).padStart(2, '0')
const round = (value: number) => Number(value.toFixed(1))

/** Hourly community load (kW) — morning and evening peaks. */
const hourlyLoad = (h: number) =>
  round(55 + 22 * Math.sin(((h % 24) - 7) / 24 * 2 * Math.PI) + 9 * Math.cos(((h % 24) - 19) / 12 * 2 * Math.PI))

export const edaProfile: EDAProfile = {
  row_count: 35_040,
  series_count: 1,
  resolution: '15min',
  duration: '365 days',
  time_coverage: { start: '2024-01-01T00:00:00Z', end: '2024-12-31T23:45:00Z', span_hours: 8_784 },
  missing_percentage: 0.4,
  duplicate_timestamps: 0,
  outlier_count: 37,
  daily_seasonality: true,
  weekly_seasonality: true,
  detected_seasonality: ['24h diurnal', '168h weekly', 'Winter heating uplift'],
  quality: { missing_values: 140, duplicates: 0, gaps: 3, constant_columns: ['site_id'], parse_failures: 0, outliers: 37 },
  correlations: [
    { feature: 'temperature_c', correlation: -0.71 },
    { feature: 'irradiance_wm2', correlation: -0.38 },
    { feature: 'hour_of_day', correlation: 0.52 },
    { feature: 'is_weekend', correlation: -0.21 },
  ],
  line_chart: Array.from({ length: 96 }, (_, i) => ({
    timestamp: `2024-03-${pad(11 + Math.floor(i / 24))}T${pad(i % 24)}:00:00Z`,
    value: hourlyLoad(i),
  })),
  target_column: 'load_kw',
  timestamp_column: 'timestamp',
  numeric_columns: ['load_kw', 'temperature_c', 'irradiance_wm2'],
  // 60 days of daily mean / min / max, a winter uplift that fades, one day without data.
  daily_overview: Array.from({ length: 60 }, (_, d) => {
    const date = new Date(Date.UTC(2024, 0, 1 + d)).toISOString().slice(0, 10)
    if (d === 17) return { date, mean: null, min: null, max: null }
    const mean = round(60 - d * 0.15 + 6 * Math.sin(d / 7 * 2 * Math.PI))
    return { date, mean, min: round(mean - 24), max: round(mean + 27) }
  }),
  analysis: {
    summary: { count: 34_900, mean: 55.2, std: 14.8, min: 18.4, p05: 33.1, p25: 44.6, p50: 54.9, p75: 65.3, p95: 79.8, max: 112.6, zero_share: 0.002, negative_count: 0 },
    histogram: {
      edges: Array.from({ length: 31 }, (_, i) => round(18.4 + i * 3.14)),
      counts: Array.from({ length: 30 }, (_, i) => Math.round(2600 * Math.exp(-(((i - 11.5) / 5.5) ** 2)))),
    },
    hourly_profile: Array.from({ length: 24 }, (_, h) => ({
      hour: h,
      weekday_mean: hourlyLoad(h),
      weekend_mean: round(hourlyLoad(h) * 0.82),
      p10: round(hourlyLoad(h) - 11),
      p90: round(hourlyLoad(h) + 12),
    })),
    weekly_heatmap: Array.from({ length: 168 }, (_, i) => ({
      weekday: Math.floor(i / 24),
      hour: i % 24,
      mean: round(hourlyLoad(i % 24) * (Math.floor(i / 24) >= 5 ? 0.82 : 1)),
    })),
    acf: Array.from({ length: 168 }, (_, i) => {
      const lag = i + 1
      return { lag_hours: lag, value: Number((0.55 * Math.cos(lag / 24 * 2 * Math.PI) + (lag % 168 === 0 ? 0.35 : 0.2) * Math.exp(-lag / 200)).toFixed(3)) }
    }),
    gaps: {
      count: 3,
      longest: [
        { start: '2024-01-18T00:00:00+00:00', end: '2024-01-19T00:00:00+00:00', hours: 24 },
        { start: '2024-02-03T11:45:00+00:00', end: '2024-02-03T14:00:00+00:00', hours: 2.25 },
        { start: '2024-02-20T06:00:00+00:00', end: '2024-02-20T06:30:00+00:00', hours: 0.5 },
      ],
    },
    outliers: {
      count: 37,
      low_bound: 13.5,
      high_bound: 96.4,
      samples: [
        { timestamp: '2024-01-09T18:15:00+00:00', value: 112.6 },
        { timestamp: '2024-01-10T18:00:00+00:00', value: 108.2 },
        { timestamp: '2024-02-14T03:30:00+00:00', value: 9.1 },
      ],
    },
  },
}

/** Native 15-min rows of one day of the profiled target (the Day view). */
export const seriesDay: ForecastSeriesDay = {
  date: '2024-02-29',
  points: Array.from({ length: 96 }, (_, i) => ({
    timestamp: `2024-02-29T${pad(Math.floor(i / 4))}:${pad((i % 4) * 15)}:00`,
    value: round(hourlyLoad(i / 4) + 3 * Math.sin(i)),
  })),
  prev_date: '2024-02-28',
  next_date: null,
  first_date: '2024-01-01',
  last_date: '2024-02-29',
}

/** Engine catalog as `GET /forecast-tasks/model-catalog` returns it for electric demand. */
export const modelCatalog: ForecastModelCatalog = {
  engines: [{ id: 'ezcross', name: 'ezcross-engine', description: 'In-house district energy optimisation and forecasting engine' }],
  models: [
    { id: 'auto', engine_id: 'ezcross', name: 'Auto (best on validation)', description: 'Runs every available candidate on the validation window and keeps the best by the primary metric.', available: true, unavailable_reason: null, supports_quantiles: true, lookback: null, params: [], required_covariates: [], training_period: null },
    {
      id: 'seasonal_naive', engine_id: 'ezcross', name: 'Seasonal naive', description: 'Repeats the value one season earlier.', available: true, unavailable_reason: null, supports_quantiles: false,
      lookback: null,
      params: [{ key: 'season', label: 'Season', type: 'select', default: 'day', min: null, max: null, step: null, options: [{ value: 'day', label: 'Day (24 h)' }, { value: 'week', label: 'Week (168 h)' }], description: 'Which earlier period is repeated.' }],
      required_covariates: [],
      training_period: null,
    },
    {
      id: 'quantile_gbm', engine_id: 'ezcross', name: 'LightGBM quantile', description: 'Gradient-boosted trees on lag and calendar features, one model per quantile.', available: true, unavailable_reason: null, supports_quantiles: true,
      lookback: { default_days: 7, min_days: 1, max_days: 60, editable: true },
      params: [
        { key: 'n_estimators', label: 'Trees', type: 'int', default: 200, min: 50, max: 1000, step: 50, options: null, description: 'Boosting rounds.' },
        { key: 'learning_rate', label: 'Learning rate', type: 'float', default: 0.05, min: 0.01, max: 0.3, step: 0.01, options: null, description: 'Shrinkage per tree.' },
      ],
      required_covariates: [],
      training_period: null,
    },
    {
      id: 'tide', engine_id: 'ezcross', name: 'TiDE (pretrained)', description: 'Time-series Dense Encoder loaded from the trusted model registry.', available: true, unavailable_reason: null, supports_quantiles: true,
      lookback: { default_days: 7, min_days: 7, max_days: 365, editable: true },
      params: [],
      required_covariates: ['temperature_2m', 'sunshine_duration', 'shortwave_radiation', 'relative_humidity_2m', 'precipitation', 'cloud_cover'],
      training_period: { start: '2024-01-01', end: '2025-06-30' },
    },
    { id: 'lstm', engine_id: 'ezcross', name: 'LSTM (pretrained)', description: 'Recurrent neural network loaded from the trusted model registry.', available: false, unavailable_reason: 'No trained model artifact installed', supports_quantiles: true, lookback: null, params: [], required_covariates: [], training_period: null },
  ],
  auto: { candidates: ['seasonal_naive', 'quantile_gbm'] },
}

/** Three runs of task 7: two finished (the second wins MAE and RMSE), one still running. */
export const taskRuns: ForecastTaskRun[] = [
  { experiment_id: 94, name: 'Run 3', status: 'running', progress_pct: 40, created_at: '2024-03-15T10:12:00Z', completed_at: null, duration_sec: null, error_message: null, model_id: 'auto', model_label: 'Auto (best on validation)', chosen_model_id: null, fallback_reason: null, primary_metric: 'rmse', metrics: null, forecast_type: 'electric_demand', dataset_id: 11, target_column: 'load_kw', horizon_hours: 24, validation_days: 1 },
  { experiment_id: 93, name: 'Run 2', status: 'completed', progress_pct: 100, created_at: '2024-03-15T10:05:00Z', completed_at: '2024-03-15T10:06:10Z', duration_sec: 70, error_message: null, model_id: 'quantile_gbm', model_label: 'LightGBM quantile', chosen_model_id: 'quantile_gbm', fallback_reason: null, primary_metric: 'rmse', metrics: { mae: 3.84, rmse: 5.12, smape: 7.9, wql: 0.061 }, settings: 'Trees 200 · 90 d lookback', forecast_type: 'electric_demand', dataset_id: 11, target_column: 'load_kw', horizon_hours: 24, validation_days: 1 },
  { experiment_id: 92, name: 'Run 1', status: 'completed', progress_pct: 100, created_at: '2024-03-15T09:58:00Z', completed_at: '2024-03-15T09:58:20Z', duration_sec: 20, error_message: null, model_id: 'seasonal_naive', model_label: 'Seasonal naive', chosen_model_id: 'seasonal_naive', fallback_reason: null, primary_metric: 'rmse', metrics: { mae: 5.21, rmse: 7.03, smape: 6.8 }, settings: 'Daily (24 h)', forecast_type: 'electric_demand', dataset_id: 11, target_column: 'load_kw', horizon_hours: 24, validation_days: 1 },
  // Another target: its (smaller) errors are shown but never ranked against the load runs.
  { experiment_id: 91, name: 'Run 0', status: 'completed', progress_pct: 100, created_at: '2024-03-14T09:00:00Z', completed_at: '2024-03-14T09:00:20Z', duration_sec: 20, error_message: null, model_id: 'seasonal_naive', model_label: 'Seasonal naive', chosen_model_id: 'seasonal_naive', fallback_reason: null, primary_metric: 'rmse', metrics: { mae: 1.2, rmse: 1.6, smape: 3.1 }, settings: 'Daily (24 h)', forecast_type: 'electric_demand', dataset_id: 11, target_column: 'temperature_c', horizon_hours: 24, validation_days: 1 },
  // Run before the task switched to price forecasting: listed under Market price, not with the load runs.
  { experiment_id: 90, name: 'Price run', status: 'completed', progress_pct: 100, created_at: '2024-03-13T09:00:00Z', completed_at: '2024-03-13T09:00:20Z', duration_sec: 20, error_message: null, model_id: 'ets', model_label: 'Holt-Winters (ETS)', chosen_model_id: 'ets', fallback_reason: null, primary_metric: 'mae', metrics: { mae: 9.4, rmse: 12.8, smape: 11.2 }, settings: 'Additive damped', forecast_type: 'market_price', dataset_id: 11, target_column: 'price_eur_mwh', horizon_hours: 24, validation_days: 1 },
]

export const cleanEdaProfile: EDAProfile = {
  ...edaProfile,
  missing_percentage: 0,
  outlier_count: 0,
  weekly_seasonality: false,
  detected_seasonality: [],
  quality: { missing_values: 0, duplicates: 0, gaps: 0, constant_columns: [], parse_failures: 0, outliers: 0 },
  correlations: [],
}

const baseTask: ForecastTask = {
  id: 0,
  workspace_id: 1,
  owner_id: 1,
  name: '',
  forecast_type: 'electric_demand',
  historical_source: { kind: 'upload', datasetId: 11 },
  start_date: '2024-01-01',
  end_date: '2024-12-31',
  dataset_id: 11,
  target_column: 'load_kw',
  timestamp_column: 'timestamp',
  series_id_column: null,
  column_mappings: {},
  eda_profile: edaProfile,
  dataset_fingerprint: 'sha256:5d1c…9ae0',
  use_multivariate: true,
  covariate_provider: 'open_meteo',
  covariate_provider_config: {},
  feature_pack: 'electric_demand_default',
  selected_covariates: ['temperature_2m', 'shortwave_radiation', 'hour_of_day', 'day_of_week'],
  model_id: 'auto',
  metrics: ['rmse', 'mae', 'smape'],
  primary_metric: 'rmse',
  advanced_config: { engine_id: 'ezcross', horizon_hours: 24, validation_days: 1, rolling_backtest_windows: 3, rolling_stride: 24 },
  latest_experiment_id: null,
  latest_experiment: null,
  schedule_policy: { mode: 'run_now' },
  created_at: '2024-03-01T08:00:00Z',
  updated_at: '2024-03-14T08:00:00Z',
}

export const forecastTasks: ForecastTask[] = [
  {
    ...baseTask,
    id: 7,
    name: 'Amsterdam-Noord community demand',
    latest_experiment_id: 88,
    latest_experiment: {
      id: 88, status: 'completed', results: null, completed_at: '2024-03-14T06:02:00Z',
      started_at: '2024-03-14T06:00:00Z', metrics: { rmse: 6.8, mae: 4.9, smape: 7.2 }, valid_through: '2099-01-01T00:00:00Z',
    },
    schedule_policy: { mode: 'schedule', firstRunAt: '2024-03-15T05:00:00Z', timezone: 'Europe/Amsterdam', repeatEveryDays: 1 },
  },
  {
    ...baseTask,
    id: 8,
    name: 'Leuven campus PV 250 kWp',
    forecast_type: 'pv_generation',
    dataset_id: 14,
    target_column: 'pv_kw',
    model_id: 'tide',
    primary_metric: 'mae',
    latest_experiment_id: 91,
    latest_experiment: {
      id: 91, status: 'completed', results: null, completed_at: '2024-03-10T06:02:00Z',
      started_at: '2024-03-10T06:00:00Z', valid_through: '2024-03-11T06:00:00Z',
    },
    schedule_policy: { mode: 'schedule', firstRunAt: '2024-03-11T04:30:00Z', timezone: 'Europe/Brussels', repeatEveryDays: 7 },
  },
  {
    ...baseTask,
    id: 9,
    name: 'EPEX NL day-ahead price',
    forecast_type: 'market_price',
    dataset_id: 13,
    target_column: 'price_eur_mwh',
    model_id: 'seasonal_naive',
    primary_metric: 'smape',
    eda_profile: null,
  },
  {
    ...baseTask,
    id: 10,
    name: 'Uppsala Gottsunda heat pumps',
    forecast_type: 'heat_demand',
    dataset_id: null,
    target_column: 'heat_demand_kw',
    historical_source: { kind: 'api', provider: 'ioe', endpoint: 'urn:ngsi-ld:Building:SE-UPP-021' },
    eda_profile: null,
  },
]

// ── Run result (real `/experiments/:id` + `/results` shape) ──────────────────

/** Two validation days, hourly: actual vs P50 forecast with a P10–P90 band. */
const forecastRows = Array.from({ length: 48 }, (_, h) => {
  const forecasted = hourlyLoad(h)
  return {
    timestamp: `2024-03-${pad(15 + Math.floor(h / 24))}T${pad(h % 24)}:00:00`,
    actual: round(forecasted + 4 * Math.sin(h * 1.3)),
    forecasted,
    p10: round(forecasted * 0.9),
    p90: round(forecasted * 1.1),
    temperature_2m: round(6 + 4 * Math.sin(((h % 24) - 9) / 24 * 2 * Math.PI)),
    shortwave_radiation: Math.max(0, round(420 * Math.sin(((h % 24) - 6) / 12 * Math.PI))),
    hour: h % 24,
  }
})

export const forecastRunResults: ExperimentResults = {
  metrics: { rmse: 2.9, mae: 2.5, smape: 4.4, r2: 0.94 },
  chartData: [],
  forecastRows,
  rawOutput: '{"status":"ok","champion":"tide","folds":3}',
  forecastConfig: {
    modelName: 'TiDE community load',
    modelVersion: 4,
    artifactSha256: '9f2c41ab7d0e5c33a1',
    updateTime: '2024-03-14T06:02:00Z',
    resolutionMinutes: 60,
    forecastHorizonSteps: 48,
    targetRole: 'load',
    seriesRoles: ['load', 'weather'],
  },
  backtest: {
    mode: 'expanding',
    stride: 24,
    horizon: 24,
    folds: 3,
    perFold: [0, 1, 2].map((foldIndex) => ({
      foldIndex,
      originTimestamp: `2024-03-${pad(12 + foldIndex)}T00:00:00Z`,
      steps: 24,
      metrics: { mae: 2.4 + foldIndex * 0.2, rmse: 3.1 + foldIndex * 0.25 },
    })),
    aggregate: { mae: { mean: 2.6, std: 0.16 }, rmse: { mean: 3.35, std: 0.2 } },
  },
}

const runLogs = [
  '[06:00:01] Queued forecast run #88 on worker digires-celery-1',
  '[06:00:03] Loading environment data...',
  '[06:00:05] Loaded 35 040 rows · target load_kw · covariates temperature_2m, shortwave_radiation',
  '[06:00:40] Running dataset-backed forecasting workflow (2 validation day(s), 48 horizon step(s))...',
  '[06:01:10] WARNING: 3 gaps in temperature_2m filled by interpolation',
  '[06:01:52] Evaluating against actuals · rolling-origin backtest, 3 folds',
  '[06:02:00] Forecast completed · champion tide',
]

export const forecastRun: Experiment = {
  id: 88,
  name: 'Amsterdam-Noord community demand - Forecast Run',
  environmentId: 3,
  environmentName: 'Amsterdam-Noord Energy Community',
  engineId: 'ezcross',
  engineName: 'ezcross',
  service: 'forecasting',
  datasetId: 11,
  targetColumn: 'load_kw',
  baselineColumn: null,
  covariateColumns: ['temperature_2m', 'shortwave_radiation'],
  forecastTaskId: 7,
  forecastType: 'electric_demand',
  algorithmIds: ['tide'],
  kpiIds: ['rmse', 'mae', 'smape', 'r2'],
  forecastHorizonDays: 2,
  validationWindowDays: 2,
  weatherSource: 'open_meteo',
  status: 'completed',
  progressPct: 100,
  logs: runLogs,
  results: forecastRunResults,
  errorMessage: null,
  createdAt: '2024-03-14T06:00:00Z',
  completedAt: '2024-03-14T06:02:00Z',
  durationSec: 124,
}

export const forecastDrift: DriftReport = {
  accuracyTrend: [
    { experimentId: 81, createdAt: '2024-03-08T06:00:00Z', mae: 2.2, rmse: 2.7 },
    { experimentId: 83, createdAt: '2024-03-10T06:00:00Z', mae: 2.4, rmse: 2.9 },
    { experimentId: 85, createdAt: '2024-03-12T06:00:00Z', mae: 2.3, rmse: 2.8 },
    { experimentId: 88, createdAt: '2024-03-14T06:00:00Z', mae: 2.5, rmse: 2.9 },
  ],
  psi: 0.06,
  driftVerdict: 'stable',
  message: 'Residual distribution is stable across the validation window.',
}

/** Waiting in the job queue: no progress, no log yet. */
export const queuedForecastRun: Experiment = {
  ...forecastRun,
  id: 92,
  status: 'queued',
  progressPct: 0,
  logs: [],
  results: null,
  createdAt: new Date(Date.now() - 42_000).toISOString(),
  completedAt: null,
  durationSec: null,
}

/** Mid-training, log streaming. */
export const runningForecastRun: Experiment = {
  ...queuedForecastRun,
  id: 93,
  status: 'running',
  progressPct: 48,
  logs: runLogs.slice(0, 4),
  createdAt: new Date(Date.now() - 95_000).toISOString(),
}

/** Failed while training (the real "dataset file missing" failure). */
export const failedForecastRun: Experiment = {
  ...forecastRun,
  id: 94,
  status: 'failed',
  progressPct: 55,
  results: null,
  logs: runLogs.slice(1, 4),
  errorMessage: 'Dataset file not found: uploads/users/92/datasets/data_with_avg_weather_openmeteo.csv',
  completedAt: '2024-03-14T06:00:41Z',
  durationSec: 41,
}

/** Older run saved before full forecast rows: metrics and a one-day chart only. */
export const legacyRunResults: ExperimentResults = {
  metrics: { rmse: 3.4, mae: 2.8, mape: 5.1, r2: 0.71 },
  rawOutput: '',
  chartData: Array.from({ length: 24 }, (_, h) => ({ t: `${pad(h)}:00`, actual: round(hourlyLoad(h) + 3 * Math.cos(h)), forecasted: hourlyLoad(h) })),
}

export const legacyForecastRun: Experiment = {
  ...forecastRun,
  id: 61,
  forecastHorizonDays: 1,
  logs: [],
  results: legacyRunResults,
}

export const workspaceDatasets: Dataset[] = [
  {
    id: 11, name: 'Amsterdam-Noord community load 2024 (15-min)', description: null, file_type: 'CSV', category: 'DEMAND',
    file_size_bytes: 4_812_300, row_count: 35_040, metadata_: { columns: ['timestamp', 'load_kw', 'temperature_c'], resolution_minutes: 15 },
    tags: ['NL'], uploaded_by: 1, created_at: '2024-01-05T08:00:00Z', updated_at: '2024-01-05T08:00:00Z',
  },
  {
    id: 14, name: 'Leuven PV 250 kWp generation', description: null, file_type: 'CSV', category: 'PV',
    file_size_bytes: 1_204_000, row_count: 8_784, metadata_: { columns: ['timestamp', 'pv_kw', 'irradiance_wm2'], resolution_minutes: 60 },
    tags: ['BE'], uploaded_by: 1, created_at: '2024-01-09T08:00:00Z', updated_at: '2024-01-09T08:00:00Z',
  },
]

/** KNMI crawl of every weather feature for the next 24 h (what `forecast-data/crawl` answers). */
export const forecastDataCrawl: ForecastDataCrawl = {
  provider: 'open_meteo',
  model: 'knmi_seamless',
  horizon_hours: 24,
  latitude: 51.4416,
  longitude: 5.4697,
  features: ['temperature', 'humidity', 'wind_speed', 'cloud_cover', 'irradiance', 'direct_irradiance', 'diffuse_irradiance'],
  unsupported_features: [],
  recommended_features: ['temperature', 'humidity', 'hour', 'weekday', 'holiday', 'target_lag_24h', 'rolling_mean_24h'],
  covered: true,
  valid_through: '2024-03-16T23:00',
  available_features: ['temperature', 'humidity', 'wind_speed', 'cloud_cover', 'irradiance', 'direct_irradiance', 'diffuse_irradiance'],
  rows: 48,
  start: '2024-03-15T00:00',
  end: '2024-03-16T23:00',
  summary: [
    { feature: 'temperature', variable: 'temperature_2m', min: 3.2, mean: 8.4, max: 13.9 },
    { feature: 'humidity', variable: 'relative_humidity_2m', min: 58, mean: 76.5, max: 94 },
    { feature: 'wind_speed', variable: 'wind_speed_10m', min: 4.1, mean: 11.8, max: 22.6 },
    { feature: 'cloud_cover', variable: 'cloud_cover', min: 12, mean: 64.2, max: 100 },
    { feature: 'irradiance', variable: 'shortwave_radiation', min: 0, mean: 118.3, max: 512 },
    { feature: 'direct_irradiance', variable: 'direct_radiation', min: 0, mean: 61.7, max: 344 },
    { feature: 'diffuse_irradiance', variable: 'diffuse_radiation', min: 0, mean: 56.6, max: 190 },
  ],
}

/** Champion/challenger leaderboard fixture for task 7. */
export const taskLeaderboard: TaskLeaderboardResponse = {
  forecast_task_id: 7,
  forecast_task_name: 'Amsterdam-Noord community demand',
  forecast_type: 'electric_demand',
  higher_is_better: false,
  policy: {
    id: 1,
    forecast_task_id: 7,
    primary_metric: 'rmse',
    min_improvement_pct: 2.0,
    auto_promote_enabled: true,
    retrain_cron: '0 2 * * *',
    champion_experiment_id: 93,
    champion_algorithm: 'quantile_gbm',
    champion_metric_value: 5.12,
    last_evaluated_at: '2024-03-15T10:06:15Z',
    created_at: '2024-03-01T08:00:00Z',
    updated_at: '2024-03-15T10:06:15Z',
  },
  leaderboard: [
    {
      rank: 1,
      experiment_id: 93,
      experiment_name: 'Run 2',
      algorithm: 'quantile_gbm',
      primary_metric: 'rmse',
      primary_metric_value: 5.12,
      metrics: { smape: 7.9, mae: 3.84, rmse: 5.12, r2: 0.91, pinball: 0.061, crps: null },
      delta_vs_champion: 0,
      improvement_pct_vs_champion: 0,
      beats_threshold: false,
      role: 'champion',
      completed_at: '2024-03-15T10:06:10Z',
    },
    {
      rank: 2,
      experiment_id: 92,
      experiment_name: 'Run 1',
      algorithm: 'seasonal_naive',
      primary_metric: 'rmse',
      primary_metric_value: 7.03,
      metrics: { smape: 6.8, mae: 5.21, rmse: 7.03, r2: 0.84, pinball: null, crps: null },
      delta_vs_champion: 1.91,
      improvement_pct_vs_champion: -37.3,
      beats_threshold: false,
      role: 'challenger',
      completed_at: '2024-03-15T09:58:20Z',
    },
  ],
  promotion_history: [
    {
      id: 1,
      forecast_task_id: 7,
      trigger: 'auto_evaluate',
      previous_algorithm: 'seasonal_naive',
      previous_experiment_id: 92,
      previous_metric_value: 7.03,
      new_algorithm: 'quantile_gbm',
      new_experiment_id: 93,
      new_metric_value: 5.12,
      metric_name: 'rmse',
      improvement_pct: 27.17,
      reason: 'LightGBM quantile improved RMSE by 27.17% over Seasonal naive (threshold 2.0%).',
      created_at: '2024-03-15T10:06:15Z',
    },
  ],
}
