import type { Environment, EnvironmentRun, Experiment } from '@/lib/api'
import type { ActivityItem } from '@/lib/api/activity'
import type { Schedule } from '@/lib/api/schedules'
import type { SimulationRow } from '@/types/environment-metadata'

const hoursAgo = (hours: number) => new Date(Date.now() - hours * 3_600_000).toISOString()
const hoursAhead = (hours: number) => new Date(Date.now() + hours * 3_600_000).toISOString()

// ── Simulation rows (building simulation panel) ───────────────────────────────

const baseRow = {
  year: '2025',
  isThermal: '0',
  retrofitPackage: 'basecase',
  retrofitParameters: '5.25,3.5,1.43,0.5',
  batteryScale: '1.00',
  batteryCycle: '1',
  batteryUse: '100.00',
  socMin: '10.00',
  socMax: '90.00',
  socLast: '50.00',
  chargeEff: '95.00',
  dischargeEff: '95.00',
  status: 'pending',
}

export const simulationRowsFixture: SimulationRow[] = [
  { ...baseRow, id: '1', description: 'Leidsche Rijn · PV 1.0 · BESS 200', pvFactor: '1.00', batteryCapacity: '200.00', batteryRate: '100.00', powerContract: '300.00' },
  { ...baseRow, id: '2', description: 'Leidsche Rijn · PV 1.5 · BESS 400', pvFactor: '1.50', batteryCapacity: '400.00', batteryRate: '200.00', powerContract: '300.00' },
  { ...baseRow, id: '3', description: 'Deep retrofit · heat pumps', isThermal: '1', retrofitPackage: 'advanced', pvFactor: '1.00', batteryCapacity: '100.00', batteryRate: '50.00', powerContract: '250.00' },
]

const kpis = (rowId: string, sc: number, ss: number, cost: number) => ({
  SC: sc, SS: ss, BESS: 0.49, FP: 0.51, Cap: 200, Cost: cost, row_id: rowId,
})

export const environmentRunsFixture: EnvironmentRun[] = [
  {
    id: 901,
    environment_id: 42,
    status: 'COMPLETED',
    algorithm: 'Yearly MILP',
    selected_simulation_ids: ['1', '2'],
    input_metadata_snapshot: {},
    result_summary: { by_simulation_id: { '1': kpis('1', 0.893, 0.252, 33328), '2': kpis('2', 0.842, 0.371, 29870) } },
    error_message: null,
    celery_task_id: 'c-901',
    started_at: hoursAgo(26),
    completed_at: hoursAgo(25.9),
    created_at: hoursAgo(26),
    updated_at: hoursAgo(25.9),
  },
  {
    id: 902,
    environment_id: 42,
    status: 'COMPLETED',
    algorithm: 'Rolling MPC (24h / 4h step)',
    selected_simulation_ids: ['1'],
    input_metadata_snapshot: {},
    result_summary: { by_simulation_id: { '1': kpis('1', 0.911, 0.268, 31954) } },
    error_message: null,
    celery_task_id: 'c-902',
    started_at: hoursAgo(3),
    completed_at: hoursAgo(2.8),
    created_at: hoursAgo(3),
    updated_at: hoursAgo(2.8),
  },
  {
    id: 903,
    environment_id: 42,
    status: 'FAILED',
    algorithm: 'Cost Priority',
    selected_simulation_ids: ['3'],
    input_metadata_snapshot: {},
    result_summary: null,
    error_message: 'Heat pump COP curve missing for weather station De Bilt',
    celery_task_id: 'c-903',
    started_at: hoursAgo(1),
    completed_at: hoursAgo(0.9),
    created_at: hoursAgo(1),
    updated_at: hoursAgo(0.9),
  },
]

// ── Environments ──────────────────────────────────────────────────────────────

export const environmentsFixture: Environment[] = [
  {
    id: 42,
    name: 'Leidsche Rijn LEC',
    description: 'Utrecht energy community: 1,240 kWp PV, 2.4 MWh BESS, 180 heat pumps.',
    environment_type: 'LEC',
    status: 'PUBLISHED',
    country: 'NL',
    latitude: 52.1,
    longitude: 5.05,
    metadata: { simulation_rows: simulationRowsFixture },
    experiment_count: 12,
    created_at: '2026-02-11T09:14:00Z',
    updated_at: hoursAgo(2),
  },
  {
    id: 43,
    name: 'Hyllie heat network',
    description: 'Malmö district heating flexibility with 3.5 MW heat pump cluster.',
    environment_type: 'LEC',
    status: 'DRAFT',
    country: 'SE',
    latitude: 55.56,
    longitude: 12.97,
    metadata: null,
    created_at: '2026-03-02T08:00:00Z',
    updated_at: hoursAgo(20),
  },
  {
    id: 44,
    name: 'Gent Oude Dokken · Block C',
    description: 'Mixed-use building with 640 kWp PV and EV hub.',
    environment_type: 'BUILDING',
    status: 'PUBLISHED',
    country: 'BE',
    latitude: 51.07,
    longitude: 3.73,
    metadata: { simulation_rows: simulationRowsFixture.slice(0, 1) },
    experiment_count: 1,
    created_at: '2026-05-19T12:30:00Z',
    updated_at: hoursAgo(72),
  },
  {
    id: 45,
    name: 'Eindhoven Strijp-S offices',
    description: null,
    environment_type: 'BUILDING',
    status: 'DRAFT',
    country: 'NL',
    latitude: 51.45,
    longitude: 5.46,
    metadata: null,
    created_at: '2026-08-01T10:00:00Z',
    updated_at: hoursAgo(24 * 9),
  },
]

// ── Experiments ───────────────────────────────────────────────────────────────

function experiment(overrides: Pick<Experiment, 'id' | 'name' | 'environmentId' | 'engineName' | 'service' | 'status'> & Partial<Experiment>): Experiment {
  return {
    environmentName: `Environment ${overrides.environmentId}`,
    engineId: overrides.engineName,
    datasetId: 12,
    targetColumn: 'load_kw',
    baselineColumn: null,
    covariateColumns: ['temperature_c', 'irradiance_wm2'],
    algorithmIds: ['lightgbm'],
    kpiIds: ['mape'],
    forecastHorizonDays: 1,
    progressPct: overrides.status === 'running' ? 42 : 100,
    logs: [],
    results: null,
    errorMessage: null,
    createdAt: hoursAgo(6),
    completedAt: overrides.status === 'completed' ? hoursAgo(5.5) : null,
    durationSec: 1840,
    ...overrides,
  }
}

const experimentsFixture: Experiment[] = [
  experiment({ id: 318, name: 'PV day-ahead forecast · Leidsche Rijn', environmentId: 42, engineName: 'lightgbm', service: 'forecasting', status: 'completed' }),
  experiment({ id: 319, name: 'BESS peak shaving · 2.4 MWh', environmentId: 42, engineName: 'milp', service: 'optimisation', status: 'running', createdAt: hoursAgo(1) }),
  experiment({ id: 320, name: 'Heat pump flexibility · Hyllie', environmentId: 43, engineName: 'milp', service: 'optimisation', status: 'failed', errorMessage: 'Infeasible' }),
  experiment({ id: 321, name: 'Load forecast · Strijp-S', environmentId: 45, engineName: 'prophet', service: 'forecasting', status: 'queued' }),
  experiment({
    id: 322,
    name: 'Community dispatch · Leidsche Rijn',
    environmentId: 42,
    engineName: 'metalearn',
    service: 'optimisation',
    status: 'completed',
    algorithmIds: ['metalearn_gurobi_aggregator'],
    durationSec: 4,
  }),
]

/** A day at 15 minutes for one building: PV by day, an evening load peak, the battery charging at noon. */
function dispatchDay(scale: number, date: string) {
  return Array.from({ length: 96 }, (_, i) => {
    const hour = i / 4
    const pv = Math.max(0, Math.sin(((hour - 6) / 12) * Math.PI)) * 6 * scale
    const demand = (2 + 3 * Math.exp(-((hour - 19) ** 2) / 4)) * scale
    const charge = pv > demand ? (pv - demand) / 2 : 0
    const t = `${date}T${String(Math.floor(hour)).padStart(2, '0')}:${String((i % 4) * 15).padStart(2, '0')}:00`
    return { t, pv, demand, batteryCharge: charge, gridImport: Math.max(0, demand + charge - pv), gridExport: Math.max(0, pv - demand - charge) }
  })
}

/** Two days, the second a dull one, so Home's day stepper has somewhere to go. */
const dispatchDays = (scale: number) => [...dispatchDay(scale, '2025-07-01'), ...dispatchDay(scale * 0.5, '2025-07-02')]

/** Raw `/api/v1/experiments/322/results` (the result of the solved run above). */
export const optimisationResultsApiFixture = {
  metrics: { aggregator_margin_eur: 13.69, self_sufficiency_pct: 41.2, peak_reduction_pct: 12.5, total_cost_eur: 48.2 },
  buildingNames: ['North Office', 'South Housing'],
  buildingChartData: { 'North Office': dispatchDays(1), 'South Housing': dispatchDays(0.6) },
}

/** Raw `/api/v1/experiments` rows (snake_case) for API-backed stories. */
export const experimentsApiFixture = experimentsFixture.map((item) => ({
  id: item.id,
  name: item.name,
  workspace_id: 1,
  environment_id: item.environmentId,
  engine_id: item.engineId,
  service: item.service,
  dataset_id: item.datasetId,
  algorithm_ids: item.algorithmIds,
  kpi_ids: item.kpiIds,
  forecast_horizon_days: item.forecastHorizonDays,
  status: item.status,
  progress_pct: item.progressPct,
  logs: [],
  results: null,
  error_message: item.errorMessage,
  forecast_source_experiment_id: null,
  forecast_task_id: null,
  created_at: item.createdAt,
  completed_at: item.completedAt,
  duration_sec: item.durationSec,
}))

// ── Schedules ─────────────────────────────────────────────────────────────────

const schedulesFixture: Schedule[] = [
  {
    id: 7,
    ownerId: 1,
    name: 'Nightly PV forecast · NL',
    templateConfig: { service: 'forecasting' },
    cronExpression: '0 2 * * *',
    intervalSeconds: null,
    timezone: 'Europe/Amsterdam',
    enabled: true,
    nextRunAt: hoursAhead(9),
    lastRunExperimentId: 318,
    createdAt: '2026-06-01T08:00:00Z',
    recentRuns: [{ id: 71, status: 'completed', createdAt: hoursAgo(15), durationSec: 312, metrics: { rmse: 14.2, mae: null }, errorMessage: null }],
  },
  {
    id: 8,
    ownerId: 1,
    name: 'Day-ahead BESS dispatch',
    templateConfig: { service: 'optimisation' },
    cronExpression: null,
    intervalSeconds: 21_600,
    timezone: 'Europe/Amsterdam',
    enabled: true,
    nextRunAt: hoursAhead(2),
    lastRunExperimentId: 319,
    createdAt: '2026-07-10T08:00:00Z',
    recentRuns: [{ id: 81, status: 'running', createdAt: hoursAgo(0.2), durationSec: null, metrics: null, errorMessage: null }],
  },
  {
    id: 9,
    ownerId: 1,
    name: 'Weekly heat pump flex · SE4',
    templateConfig: { service: 'optimisation' },
    cronExpression: '0 6 * * 1',
    intervalSeconds: null,
    timezone: 'Europe/Amsterdam',
    enabled: true,
    nextRunAt: hoursAhead(80),
    lastRunExperimentId: null,
    createdAt: '2026-08-12T08:00:00Z',
    recentRuns: [{ id: 91, status: 'failed', createdAt: hoursAgo(90), durationSec: 41, metrics: null, errorMessage: 'Infeasible' }],
  },
]

export const schedulesApiFixture = schedulesFixture.map((item) => ({
  id: item.id,
  owner_id: item.ownerId,
  name: item.name,
  template_config: item.templateConfig,
  cron_expression: item.cronExpression,
  interval_seconds: item.intervalSeconds,
  timezone: item.timezone,
  enabled: item.enabled,
  next_run_at: item.nextRunAt,
  last_run_experiment_id: item.lastRunExperimentId,
  created_at: item.createdAt,
  recent_runs: item.recentRuns.map((run) => ({
    id: run.id,
    status: run.status,
    created_at: run.createdAt,
    duration_sec: run.durationSec,
    metrics: run.metrics,
    error_message: run.errorMessage,
  })),
}))

// ── Activity ──────────────────────────────────────────────────────────────────

function activity(
  overrides: Pick<ActivityItem, 'category' | 'action' | 'objectType' | 'objectId' | 'objectName'> & Partial<ActivityItem>,
): ActivityItem {
  return {
    id: `${overrides.objectType}:${overrides.objectId}:${overrides.action}`,
    status: null,
    detail: null,
    environmentId: null,
    environmentName: null,
    forecastTaskId: null,
    scheduleId: null,
    actorName: 'Maya de Vries',
    occurredAt: hoursAgo(1),
    ...overrides,
  }
}

/** Change log across three days: today, yesterday and last week. */
export const activityFixture: ActivityItem[] = [
  activity({ category: 'optimisation', action: 'ran', objectType: 'experiment', objectId: 319, objectName: 'BESS peak shaving · 2.4 MWh', status: 'running', detail: 'milp', environmentId: 42, environmentName: 'Leidsche Rijn LEC', occurredAt: hoursAgo(0.2) }),
  activity({ category: 'environment', action: 'updated', objectType: 'environment', objectId: 42, objectName: 'Leidsche Rijn LEC', status: 'published', detail: 'lec', environmentId: 42, environmentName: 'Leidsche Rijn LEC', occurredAt: hoursAgo(0.5) }),
  activity({ category: 'forecast', action: 'ran', objectType: 'experiment', objectId: 318, objectName: 'PV day-ahead forecast · Leidsche Rijn', status: 'completed', detail: 'lightgbm', environmentId: 42, environmentName: 'Leidsche Rijn LEC', forecastTaskId: 12, scheduleId: 7, occurredAt: hoursAgo(0.8) }),
  activity({ category: 'simulation', action: 'ran', objectType: 'environment_run', objectId: 77, objectName: 'Yearly MILP', status: 'completed', environmentId: 42, environmentName: 'Leidsche Rijn LEC', occurredAt: hoursAgo(1) }),
  activity({ category: 'optimisation', action: 'ran', objectType: 'experiment', objectId: 320, objectName: 'Heat pump flexibility · Hyllie', status: 'failed', detail: 'milp', environmentId: 43, environmentName: 'Hyllie heat network', actorName: 'Erik Lindqvist', occurredAt: hoursAgo(26) }),
  activity({ category: 'schedule', action: 'created', objectType: 'schedule', objectId: 7, objectName: 'Nightly PV forecast · NL', status: 'enabled', scheduleId: 7, forecastTaskId: 12, occurredAt: hoursAgo(27) }),
  activity({ category: 'forecast', action: 'created', objectType: 'forecast_task', objectId: 12, objectName: 'PV generation · Leidsche Rijn', detail: 'pv_generation', forecastTaskId: 12, occurredAt: hoursAgo(28) }),
  activity({ category: 'dataset', action: 'uploaded', objectType: 'dataset', objectId: 5, objectName: 'Leidsche Rijn smart meters 2025', detail: 'demand', occurredAt: hoursAgo(24 * 6) }),
  activity({ category: 'environment', action: 'created', objectType: 'environment', objectId: 43, objectName: 'Hyllie heat network', status: 'draft', detail: 'lec', environmentId: 43, environmentName: 'Hyllie heat network', actorName: 'Erik Lindqvist', occurredAt: hoursAgo(24 * 7) }),
]

/** Raw `GET /api/v1/activity` page (snake_case) for API-backed stories. */
export function activityApiPage(items: ActivityItem[] = activityFixture, total = items.length) {
  return {
    items: items.map((item) => ({
      id: item.id,
      category: item.category,
      action: item.action,
      object_type: item.objectType,
      object_id: item.objectId,
      object_name: item.objectName,
      status: item.status,
      detail: item.detail,
      environment_id: item.environmentId,
      environment_name: item.environmentName,
      forecast_task_id: item.forecastTaskId,
      schedule_id: item.scheduleId,
      actor_name: item.actorName,
      occurred_at: item.occurredAt,
    })),
    total,
    skip: 0,
    limit: 25,
    has_more: total > items.length,
  }
}
