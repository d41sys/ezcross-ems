import type { MockApi } from '../../../.storybook/harness'
import type {
  Algorithm,
  Engine,
  Experiment,
  ExperimentResults,
  KpiOption,
  MetaLearnDatasetSummary,
} from '@/lib/api/experiments'
import type { Dataset } from '@/lib/api/datasets'
import type { Asset, Building, Environment, LEC } from '@/lib/api/environments'
import type { BuildingProfileSummary } from '@/lib/api/comparisons'
import type { AccuracyTimeSeriesPoint, ForecastModel, ModelComparisonResponse } from '@/lib/api/models'
import type {
  AggregatorDispatchPoint,
  BuildingDispatchPoint,
  ChartPoint,
  OptimizationDispatchPoint,
} from '../results-chart'

/* Deterministic DigiRES fixtures for experiment stories. Series use sin/cos
 * shapes so every render is identical (no Math.random / Date.now). */

const round = (value: number, digits = 2) => Number(value.toFixed(digits))
const pad = (n: number) => String(n).padStart(2, '0')

// ── Forecast series: Amsterdam-Noord community load, 15-min, 2 days ──────────

export const forecastSeries: ChartPoint[] = Array.from({ length: 192 }, (_, i) => {
  const hour = (i * 15) / 60
  const day = Math.floor(hour / 24) + 1
  const hod = hour % 24
  const base = 180 + 95 * Math.sin(((hod - 7) / 24) * 2 * Math.PI) + 40 * Math.sin(((hod - 17) / 12) * 2 * Math.PI)
  const actual = round(Math.max(60, base + 12 * Math.sin(i * 0.9)))
  const forecasted = round(Math.max(60, base + 7 * Math.cos(i * 0.6)))
  return {
    t: `2024-03-${pad(10 + day)} ${pad(Math.floor(hod))}:${pad((i % 4) * 15)}`,
    day,
    actual,
    forecasted,
    p10: round(forecasted * 0.9),
    p90: round(forecasted * 1.1),
  }
})

// ── Optimisation dispatch: Uppsala LEC, hourly, 3 days ───────────────────────

export const dispatchSeries: OptimizationDispatchPoint[] = Array.from({ length: 72 }, (_, i) => {
  const hod = i % 24
  const pv = round(Math.max(0, 85 * Math.sin(((hod - 6) / 13) * Math.PI)))
  const demand = round(120 + 45 * Math.sin(((hod - 8) / 24) * 2 * Math.PI) + 25 * Math.cos((hod / 6) * Math.PI))
  const batteryCharge = round(Math.max(0, pv - demand) * 0.8)
  const batteryDischarge = round(hod >= 17 && hod <= 21 ? 30 : 0)
  const gridImport = round(Math.max(0, demand - pv - batteryDischarge))
  return {
    t: `2024-06-${pad(3 + Math.floor(i / 24))} ${pad(hod)}:00`,
    hour: i,
    demand,
    pv,
    gridImport,
    gridExport: round(Math.max(0, pv - demand - batteryCharge)),
    batteryCharge,
    batteryDischarge,
    soc: round(50 + 35 * Math.sin(((hod - 10) / 24) * 2 * Math.PI)),
    netLoad: round(demand - pv),
  }
})

export const aggregatorSeries: AggregatorDispatchPoint[] = dispatchSeries.map((p, i) => ({
  t: p.t,
  timeStep: i,
  substationImport: round((p.gridImport ?? 0) * 3.2),
  substationExport: round((p.gridExport ?? 0) * 3.2),
  netLoad: round((p.netLoad ?? 0) * 3.2),
  wholesalePrice: round(0.085 + 0.045 * Math.sin(((i % 24) - 9) / 24 * 2 * Math.PI), 4),
  retailTariffImp: 0.28,
  retailTariffExp: 0.07,
}))

const BUILDING_NAMES = ['Havenstraat 12 — School', 'Kade 4 — Apartments', 'Sporthal Noord']

export const buildingDispatch: Record<string, BuildingDispatchPoint[]> = Object.fromEntries(
  BUILDING_NAMES.map((name, b) => [
    name,
    dispatchSeries.map((p, i) => ({
      t: p.t,
      timeStep: i,
      demand: round((p.demand ?? 0) * (0.3 + b * 0.1)),
      pv: round((p.pv ?? 0) * (0.35 - b * 0.05)),
      batteryCharge: round((p.batteryCharge ?? 0) * 0.3),
      batteryDischarge: round((p.batteryDischarge ?? 0) * 0.3),
      soc: p.soc,
      soe: round(((p.soc ?? 0) / 100) * 60),
      gridImport: round((p.gridImport ?? 0) * 0.3),
      gridExport: round((p.gridExport ?? 0) * 0.3),
      netLoad: round((p.netLoad ?? 0) * 0.3),
    })),
  ]),
)
export const buildingNames = BUILDING_NAMES

// ── Results payloads ─────────────────────────────────────────────────────────

const forecastResults: ExperimentResults = {
  metrics: { MAPE: 6.42, sMAPE: 6.18, RMSE: 14.7, MAE: 10.3, R2: 0.934 },
  chartData: forecastSeries.map(({ t, actual, forecasted }) => ({ t, actual, forecasted })),
  rawOutput: JSON.stringify(
    {
      engine: 'nixtla',
      algorithm: 'lightgbm',
      target: 'load_kw',
      horizon_steps: 96,
      validation_window_days: 60,
      metrics: { mape: 6.42, smape: 6.18, rmse: 14.7, mae: 10.3, r2: 0.934 },
      runtime_s: 184.2,
    },
    null,
    2,
  ),
}

export const optimisationResults: ExperimentResults = {
  metrics: {
    total_cost_eur: 18420.5,
    self_sufficiency_pct: 62.4,
    peak_reduction_pct: 21.8,
    grid_import_kwh: 412380,
  },
  chartData: [],
  rawOutput: '{"solver":"gurobi","status":"OPTIMAL","mip_gap":0.0008,"objective":18420.5}',
  perAlgorithm: {
    milp_dispatch: {
      status: 'completed',
      kpis: { total_cost_eur: 18420.5, self_sufficiency_pct: 62.4, peak_reduction_pct: 21.8, grid_import_kwh: 4123.8 },
    },
    rule_based: {
      status: 'completed',
      kpis: { total_cost_eur: 27230.8, self_sufficiency_pct: 51.2, peak_reduction_pct: 8.4, grid_import_kwh: 5301.4 },
    },
    day_ahead_aggregator: {
      status: 'error',
      kpis: {},
      error: 'Wholesale price CSV missing',
    },
  },
}

// ── Experiments ──────────────────────────────────────────────────────────────

const baseExperiment: Experiment = {
  id: 0,
  name: '',
  environmentId: 3,
  environmentName: 'Amsterdam-Noord Energy Community',
  engineId: 'nixtla',
  engineName: 'Nixtla',
  service: 'forecasting',
  datasetId: 11,
  targetColumn: 'load_kw',
  baselineColumn: null,
  covariateColumns: ['temperature_c', 'irradiance_wm2'],
  algorithmIds: ['lightgbm'],
  kpiIds: ['mape', 'rmse'],
  buildingIds: [],
  forecastHorizonDays: 1,
  forecastHorizonSteps: 96,
  validationWindowDays: 60,
  modelSelection: {},
  status: 'completed',
  progressPct: 100,
  logs: [],
  results: null,
  errorMessage: null,
  createdAt: '2024-03-14T09:12:00Z',
  completedAt: '2024-03-14T09:15:04Z',
  durationSec: 184.2,
}

export const runLogLines: string[] = [
  '[09:12:00] Queued experiment #42 on worker digires-celery-2',
  '[09:12:02] Loaded dataset "Amsterdam-Noord community load 2024 (15-min)" — 35 040 rows',
  '[09:12:03] Target column: load_kw · covariates: temperature_c, irradiance_wm2',
  '[09:12:05] Split: train 2024-01-01 → 2024-10-31 · validate last 60 days',
  '[09:12:41] LightGBM fold 1/3 — MAPE 6.91% · RMSE 15.2 kW',
  '[09:13:22] LightGBM fold 2/3 — MAPE 6.37% · RMSE 14.4 kW',
  '[09:14:08] LightGBM fold 3/3 — MAPE 5.98% · RMSE 14.5 kW',
  '[09:15:04] Completed in 184.2 s — mean MAPE 6.42%',
]

export const experiments: Experiment[] = [
  {
    ...baseExperiment,
    id: 42,
    name: 'Amsterdam-Noord day-ahead load (LightGBM)',
    logs: runLogLines,
    results: forecastResults,
  },
  {
    ...baseExperiment,
    id: 41,
    name: 'Uppsala LEC battery dispatch — winter',
    environmentId: 5,
    environmentName: 'Uppsala Solar Commons',
    engineId: 'metalearn',
    engineName: 'MetaLearn',
    service: 'optimisation',
    datasetId: null,
    targetColumn: null,
    covariateColumns: [],
    algorithmIds: ['milp_dispatch', 'rule_based', 'day_ahead_aggregator'],
    kpiIds: ['total_cost_eur', 'self_sufficiency_pct', 'peak_reduction_pct'],
    optimizationScope: 'lec',
    lecId: 2,
    buildingIds: [21, 22, 23],
    results: optimisationResults,
    createdAt: '2024-03-13T16:40:00Z',
    completedAt: '2024-03-13T16:47:31Z',
    durationSec: 451,
  },
  {
    ...baseExperiment,
    id: 40,
    name: 'Leuven PV 250 kWp generation forecast',
    environmentId: 7,
    environmentName: 'Leuven Campus Microgrid',
    algorithmIds: ['tide', 'prophet'],
    status: 'running',
    progressPct: 58,
    completedAt: null,
    durationSec: null,
    createdAt: '2024-03-14T10:02:00Z',
    logs: runLogLines.slice(0, 5),
  },
  {
    ...baseExperiment,
    id: 39,
    name: 'EPEX NL day-ahead €/MWh price forecast',
    targetColumn: 'price_eur_mwh',
    algorithmIds: ['sarima', 'naive_seasonal'],
    status: 'failed',
    progressPct: 12,
    errorMessage: 'Column price_eur_mwh contains 214 missing values',
    completedAt: '2024-03-12T08:03:11Z',
    durationSec: 11.4,
    createdAt: '2024-03-12T08:03:00Z',
  },
  {
    ...baseExperiment,
    id: 38,
    name: 'Ghent heat pump demand — cold snap',
    environmentId: 9,
    environmentName: 'Ghent Dampoort Heat Network',
    algorithmIds: ['lightgbm', 'tide'],
    status: 'queued',
    progressPct: 0,
    completedAt: null,
    durationSec: null,
    createdAt: '2024-03-14T10:05:00Z',
  },
  ...Array.from({ length: 5 }, (_, i): Experiment => ({
    ...baseExperiment,
    id: 30 - i,
    name: `Backtest sweep NL-${pad(i + 1)} (${['LightGBM', 'TiDE', 'Prophet', 'SARIMA', 'Naive seasonal'][i]})`,
    createdAt: `2024-03-0${i + 1}T12:00:00Z`,
    durationSec: 90 + i * 37,
    results: forecastResults,
  })),
]

export const completedForecast = experiments[0]
export const completedOptimisation = experiments[1]

/* API-shaped (snake_case) rows for `getExperiments`. */
export const experimentApiRows = experiments.map(e => ({
  id: e.id,
  name: e.name,
  workspace_id: 1,
  environment_id: e.environmentId,
  engine_id: e.engineId,
  service: e.service,
  dataset_id: e.datasetId,
  target_column: e.targetColumn,
  covariate_columns: e.covariateColumns,
  algorithm_ids: e.algorithmIds,
  kpi_ids: e.kpiIds,
  forecast_horizon_days: e.forecastHorizonDays,
  status: e.status,
  progress_pct: e.progressPct,
  logs: e.logs,
  results: e.results,
  error_message: e.errorMessage,
  forecast_source_experiment_id: null,
  forecast_task_id: null,
  task_id: null,
  created_at: e.createdAt,
  started_at: e.createdAt,
  completed_at: e.completedAt,
  duration_sec: e.durationSec,
}))

// ── Wizard reference data ────────────────────────────────────────────────────

export const engines: Engine[] = [
  { id: 'nixtla', name: 'Nixtla', description: 'StatsForecast / MLForecast time-series engine', licenseStatus: null },
  { id: 'metalearn', name: 'MetaLearn', description: 'CityLearn-based MILP dispatch with Gurobi', licenseStatus: 'licensed' },
  { id: 'pyomo', name: 'Pyomo (HiGHS)', description: 'Open-source LP dispatch for single buildings', licenseStatus: 'unlicensed' },
]

export const forecastAlgorithms: Algorithm[] = [
  { id: 'lightgbm', name: 'LightGBM', description: 'Gradient-boosted trees with calendar and weather features', service: 'forecasting' },
  { id: 'tide', name: 'TiDE', description: 'Time-series dense encoder, rolling 24 h horizon', service: 'forecasting' },
  { id: 'prophet', name: 'Prophet', description: 'Additive seasonality with holiday effects (NL/BE/SE)', service: 'forecasting' },
  { id: 'naive_seasonal', name: 'Naive seasonal', description: 'Same-time-last-week baseline', service: 'forecasting' },
]

export const optimisationAlgorithms: Algorithm[] = [
  { id: 'milp_dispatch', name: 'MILP dispatch', description: 'Cost-optimal PV + BESS + heat pump schedule', service: 'optimisation', maxBuildings: 500 },
  { id: 'rule_based', name: 'Rule-based', description: 'Self-consumption first, charge on PV surplus', service: 'optimisation', maxBuildings: 500 },
  { id: 'day_ahead_aggregator', name: 'Day-Ahead Aggregator', description: 'Bilevel aggregator bidding into EPEX day-ahead', service: 'optimisation', maxBuildings: 12 },
]

export const forecastKpis: KpiOption[] = [
  { id: 'rmse', label: 'RMSE' },
  { id: 'mae', label: 'MAE' },
  { id: 'r2', label: 'R²' },
  { id: 'mape', label: 'MAPE' },
  { id: 'smape', label: 'sMAPE' },
]

export const optimisationKpis: KpiOption[] = [
  { id: 'total_cost_eur', label: 'Energy Cost (€)' },
  { id: 'grid_import_kwh', label: 'Grid Import (kWh)' },
  { id: 'self_sufficiency_pct', label: 'Self-sufficiency %' },
  { id: 'peak_reduction_pct', label: 'Peak Reduction %' },
]

export const forecastModels: ForecastModel[] = [
  {
    modelId: 'lightgbm-nl-load-15m-v3',
    modelName: 'LightGBM NL community load',
    modelVersion: 3,
    algorithmId: 'lightgbm',
    targetRole: 'load',
    resolutionMinutes: 15,
    horizonSteps: 96,
    createdAt: '2024-02-28T10:00:00Z',
    artifactSha256: '9f2c1a7be4d05e38a1f6c2b7d8e90a1b2c3d4e5f60718293a4b5c6d7e8f90a1b',
    featureColumns: ['temperature_c', 'irradiance_wm2', 'hour', 'dow'],
    compatibleEngineVersion: '1.4.0',
  },
  {
    modelId: 'lightgbm-nl-load-15m-v2',
    modelName: 'LightGBM NL community load',
    modelVersion: 2,
    algorithmId: 'lightgbm',
    targetRole: 'load',
    resolutionMinutes: 15,
    horizonSteps: 96,
    createdAt: '2024-01-15T10:00:00Z',
    artifactSha256: '1a2b3c4d5e6f708192a3b4c5d6e7f8091a2b3c4d5e6f708192a3b4c5d6e7f809',
    featureColumns: ['temperature_c', 'hour', 'dow'],
    compatibleEngineVersion: '1.3.2',
  },
]

const COMMUNITY_COLUMNS = [
  'timestamp', 'load_kw', 'baseline_load_kw', 'pv_kw', 'temperature_c', 'irradiance_wm2',
  'wind_speed_ms', 'humidity_pct', 'temperature_c_forecast_20', 'irradiance_wm2_forecast_20',
]

export const datasets: Dataset[] = [
  {
    id: 11,
    name: 'Amsterdam-Noord community load 2024 (15-min)',
    description: '46 households + school, smart-meter aggregate',
    file_type: 'CSV',
    category: 'DEMAND',
    file_size_bytes: 4_812_300,
    row_count: 35_040,
    metadata_: { columns: COMMUNITY_COLUMNS, first_date: '2024-01-01', last_date: '2024-12-31', resolution_minutes: 15 },
    tags: ['NL', 'community'],
    uploaded_by: 1,
    created_at: '2024-01-05T08:00:00Z',
    updated_at: '2024-01-05T08:00:00Z',
  },
  {
    id: 12,
    name: 'Uppsala heat pump demand (hourly)',
    description: '12 ground-source heat pumps, district Gottsunda',
    file_type: 'CSV',
    category: 'DEMAND',
    file_size_bytes: 612_400,
    row_count: 8_760,
    metadata_: { columns: ['timestamp', 'heat_demand_kw', 'temperature_c'], first_date: '2023-01-01', last_date: '2023-12-31', resolution_minutes: 60 },
    tags: ['SE', 'heat'],
    uploaded_by: 1,
    created_at: '2024-01-08T08:00:00Z',
    updated_at: '2024-01-08T08:00:00Z',
  },
  {
    id: 13,
    name: 'EPEX NL day-ahead €/MWh 2024',
    description: null,
    file_type: 'CSV',
    category: 'TARIFF',
    file_size_bytes: 301_900,
    row_count: 8_784,
    metadata_: { columns: ['timestamp', 'price_eur_mwh'], first_date: '2024-01-01', last_date: '2024-12-31', resolution_minutes: 60 },
    tags: ['NL', 'market'],
    uploaded_by: 1,
    created_at: '2024-02-01T08:00:00Z',
    updated_at: '2024-02-01T08:00:00Z',
  },
]

export const metalearnDatasets: MetaLearnDatasetSummary[] = [
  { name: 'citylearn_challenge_2022_phase_1', buildingCount: 5 },
  { name: 'citylearn_challenge_2023_phase_2_local_evaluation', buildingCount: 6 },
  { name: 'uppsala_lec_2024', buildingCount: 3 },
]

export const wizardEnvironments = [
  { id: 3, name: 'Amsterdam-Noord Energy Community' },
  { id: 5, name: 'Uppsala Solar Commons' },
  { id: 7, name: 'Leuven Campus Microgrid' },
]

export const environments: Environment[] = wizardEnvironments.map((env, i) => ({
  ...env,
  description: null,
  environment_type: 'LEC',
  status: 'PUBLISHED',
  country: ['NL', 'SE', 'BE'][i],
  latitude: [52.39, 59.86, 50.88][i],
  longitude: [4.92, 17.64, 4.7][i],
  metadata: null,
  created_at: '2024-01-02T08:00:00Z',
  updated_at: '2024-01-02T08:00:00Z',
}))

const buildings: Building[] = [
  {
    id: 21, name: 'Havenstraat 12 — School', building_type: 'school', floor_area_m2: 2400, num_floors: 3,
    construction_year: 1978, height_m: 11, latitude: 59.86, longitude: 17.64, is_energy_hub: true,
    connected_to_network: true, heating_demand_kwh_m2_yr: 92, cooling_demand_kwh_m2_yr: 6,
    electricity_demand_kwh_m2_yr: 48, environment_id: 5,
  },
  {
    id: 22, name: 'Kade 4 — Apartments', building_type: 'residential', floor_area_m2: 3100, num_floors: 6,
    construction_year: 2012, height_m: 19, latitude: 59.861, longitude: 17.641, is_energy_hub: false,
    connected_to_network: true, heating_demand_kwh_m2_yr: 55, cooling_demand_kwh_m2_yr: null,
    electricity_demand_kwh_m2_yr: 34, environment_id: 5,
  },
  {
    id: 23, name: 'Sporthal Noord', building_type: 'sports', floor_area_m2: 1800, num_floors: 1,
    construction_year: 1995, height_m: 9, latitude: 59.862, longitude: 17.642, is_energy_hub: false,
    connected_to_network: false, heating_demand_kwh_m2_yr: null, cooling_demand_kwh_m2_yr: null,
    electricity_demand_kwh_m2_yr: null, environment_id: 5,
  },
]

const assets: Asset[] = [
  { id: 101, name: 'Roof PV', asset_type: 'pv', capacity_kw: 120, storage_kwh: null, efficiency: 0.2, environment_id: 5, building_id: 21 },
  { id: 102, name: 'School BESS', asset_type: 'battery', capacity_kw: 60, storage_kwh: 215, efficiency: 0.92, environment_id: 5, building_id: 21 },
  { id: 103, name: 'Heat pump', asset_type: 'heat_pump', capacity_kw: 45, storage_kwh: null, efficiency: 3.4, environment_id: 5, building_id: 22 },
]

const lecs: LEC[] = [
  {
    id: 2, name: 'Gottsunda LEC', description: 'Shared 400 kVA transformer, P2P trading',
    transformer_capacity_kw: 400, topologies: {}, environment_id: 5, building_ids: [21, 22, 23],
    created_at: '2024-01-03T08:00:00Z', updated_at: '2024-01-03T08:00:00Z',
  },
]

const buildingProfiles: BuildingProfileSummary[] = [
  { kind: 'demand', year: 2023, row_count: 8760 },
  { kind: 'demand', year: 2024, row_count: 8784 },
]

// ── Model comparison / accuracy ──────────────────────────────────────────────

export const modelComparison: ModelComparisonResponse = {
  models: [
    { id: 'lightgbm', name: 'LightGBM', smape: 6.18, mae: 10.3, rmse: 14.7, r2: 0.934, status: 'trained' },
    { id: 'tide', name: 'TiDE', smape: 6.95, mae: 11.8, rmse: 16.2, r2: 0.918, status: 'trained' },
    { id: 'prophet', name: 'Prophet', smape: 9.41, mae: 15.6, rmse: 21.9, r2: 0.861, status: 'available' },
    { id: 'naive_seasonal', name: 'Naive seasonal', smape: 12.7, mae: 19.4, rmse: 27.3, r2: 0.774, status: 'available' },
    { id: 'chronos', name: 'Chronos (zero-shot)', smape: null, mae: null, rmse: null, r2: null, status: 'placeholder' },
  ],
  best_model: 'lightgbm',
  dataset: 'Amsterdam-Noord community load 2024 (15-min)',
  comparison_time_ms: 412.6,
}

export const accuracySeries: AccuracyTimeSeriesPoint[] = Array.from({ length: 30 }, (_, i) => ({
  date: `2024-03-${pad(i + 1)}`,
  smape: round(6.2 + 1.4 * Math.sin(i / 3) + 0.5 * Math.cos(i / 1.7)),
  mae: round(10.1 + 2.2 * Math.sin(i / 4 + 1)),
  count: 96,
}))

// ── mockApi routes (specific keys first — first substring match wins) ────────

export const wizardMockApi: MockApi = {
  '/metalearn/datasets/': ['Building_1', 'Building_2', 'Building_3', 'Building_4', 'Building_5'],
  '/metalearn/datasets': metalearnDatasets.map(d => ({ name: d.name, building_count: d.buildingCount })),
  '/engines/nixtla/algorithms': forecastAlgorithms,
  '/engines/metalearn/algorithms': optimisationAlgorithms,
  '/engines/pyomo/algorithms': optimisationAlgorithms,
  '/engines': engines.map(e => ({ id: e.id, name: e.name, description: e.description, license_status: e.licenseStatus })),
  '/datasets': datasets,
  '/models': forecastModels.map(m => ({
    model_id: m.modelId,
    model_name: m.modelName,
    model_version: m.modelVersion,
    algorithm_id: m.algorithmId,
    target_role: m.targetRole,
    resolution_minutes: m.resolutionMinutes,
    horizon_steps: m.horizonSteps,
    created_at: m.createdAt,
    artifact_sha256: m.artifactSha256,
    feature_columns: m.featureColumns,
    compatible_engine_version: m.compatibleEngineVersion,
  })),
  '/buildings/': buildingProfiles,
  '/lecs': lecs,
  '/buildings': buildings,
  '/assets': assets,
  '/environments/': (url: string) => environments.find(e => url.endsWith(`/environments/${e.id}`)) ?? environments[0],
}

/** Seed the wizard's sessionStorage draft so a story opens on a given step. */
export function seedWizardDraft(draft: Record<string, unknown>): () => void {
  const base = {
    step: 1, name: '', service: null, environmentId: null, scope: null, lecId: null, buildingIds: [],
    engineId: null, datasetId: null, targetColumn: null, baselineColumn: null, covariateColumns: [],
    forecastHorizonDays: 60, forecastHorizonSteps: null, validationWindowDays: 60, algorithmIds: [],
    kpiIds: [], modelSelection: {}, weatherSource: 'off',
    metalearn: {
      datasetName: null, buildings: [], profileMap: {}, randomSeed: 42, simulationStartTimeStep: 0,
      simulationEndTimeStep: 95, episodeTimeSteps: 96, secondsPerTimeStep: 900,
    },
    scopeDerivedBuildings: false,
  }
  sessionStorage.setItem('wizard_draft', JSON.stringify({ ...base, ...draft }))
  return () => sessionStorage.removeItem('wizard_draft')
}
