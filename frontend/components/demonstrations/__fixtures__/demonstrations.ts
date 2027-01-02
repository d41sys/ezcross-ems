import type { Asset, Building, Environment } from '@/lib/api/environments'
import type { Experiment, ExperimentResults } from '@/lib/api/experiments'
import { useExperimentsV2, type ExperimentsV2State } from '../store'

/* ── Deterministic time series ─────────────────────────────────────────── */

/** Monday 13 July 2026, 00:00 UTC. */
const START = Date.UTC(2026, 6, 13, 0, 0, 0)
const HOUR = 3_600_000

const round1 = (v: number) => Math.round(v * 10) / 10

/** Household-shaped demand: morning bump, evening peak, lower weekends. */
function demandKw(i: number, scale = 1): number {
  const h = i % 24
  const weekend = Math.floor(i / 24) % 7 >= 5
  const base = 140 + 60 * Math.sin(((h - 6) / 24) * 2 * Math.PI) + (h >= 17 && h <= 20 ? 120 : 0)
  return round1((weekend ? base * 0.82 : base) * scale)
}

/** Clear-sky PV bell for a 450 kWp array in July (~0.8 peak factor). */
function pvKw(i: number, kwp = 450): number {
  const h = i % 24
  if (h < 5 || h > 21) return 0
  return round1(kwp * 0.8 * Math.sin(((h - 5) / 16) * Math.PI) * (0.88 + 0.12 * Math.cos(i / 7)))
}

function dispatchRows(hours: number, scale = 1) {
  let soc = 50
  return Array.from({ length: hours }, (_, i) => {
    const demand = demandKw(i, scale)
    const pv = pvKw(i, 450 * scale)
    const surplus = pv - demand
    const batteryCharge = surplus > 0 ? round1(Math.min(surplus, 250 * scale)) : 0
    const batteryDischarge = surplus < 0 && (i % 24) >= 17 ? round1(Math.min(-surplus, 250 * scale)) : 0
    soc = Math.max(10, Math.min(95, soc + (batteryCharge - batteryDischarge) / (10 * scale)))
    const netLoad = round1(demand - pv + batteryCharge - batteryDischarge)
    return {
      t: `${String(i % 24).padStart(2, '0')}:00`,
      timeStep: i,
      hour: i % 24,
      demand,
      pv,
      batteryCharge,
      batteryDischarge,
      soc: round1(soc),
      gridImport: Math.max(0, netLoad),
      gridExport: Math.max(0, -netLoad),
      netLoad,
      substationImport: Math.max(0, netLoad),
      substationExport: Math.max(0, -netLoad),
      wholesalePrice: round1(62 + 38 * Math.sin(((i % 24) - 12) / 24 * 2 * Math.PI) + ((i % 24) >= 17 && (i % 24) <= 20 ? 45 : 0)),
    }
  })
}

/* ── Experiments (backend snake_case shape) ────────────────────────────── */

const BUILDING_NAMES = ['Residential block A', 'Residential block B', 'School De Regenboog']

function optimisationResults(scale: number, energyCost: number): ExperimentResults {
  const chartData = dispatchRows(168, scale)
  return {
    metrics: {
      total_cost_eur: energyCost,
      aggregator_margin_eur: round1(62 * scale),
      self_sufficiency_pct: round1(52 + scale * 11),
      self_consumption_pct: round1(78 + scale * 6),
      peak_reduction_pct: round1(18 + scale * 7),
      grid_import_kwh: round1(21_480 / scale),
      grid_export_kwh: round1(1_240 * scale),
      peak_import_kw: round1(512 / scale),
      pv_generation_kwh: round1(18_960 * scale),
      bess_charge_kwh: round1(4_210 * scale),
      bess_discharge_kwh: round1(3_880 * scale),
    },
    chartData,
    aggregatorChartData: chartData,
    buildingChartData: Object.fromEntries(
      BUILDING_NAMES.map((name, b) => [name, dispatchRows(48, (0.3 + b * 0.05) * scale)]),
    ),
    buildingNames: BUILDING_NAMES,
    rawOutput: 'HiGHS 1.7.2 — optimal solution found (gap 0.42%)',
    perAlgorithm: {
      metalearn_gurobi_aggregator: {
        status: 'completed',
        solver: 'gurobi',
        kpis: { total_cost_eur: energyCost, peak_reduction_pct: round1(18 + scale * 7), self_sufficiency_pct: round1(52 + scale * 11) },
      },
      rule_based_soc: {
        status: 'completed',
        kpis: { total_cost_eur: round1(energyCost * 1.2), peak_reduction_pct: 9.4, self_sufficiency_pct: 47.1 },
      },
    },
    solverSettings: {
      prosumer_retail_import_price: 0.24,
      prosumer_retail_export_price: 0.07,
      grid_nominal_power: 630,
      mip_gap: 0.005,
      time_limit: 300,
      scheduling_mode: 'aggregator',
    },
  }
}

function forecastResults(kind: 'electric_demand' | 'pv_generation'): ExperimentResults {
  const forecastRows = Array.from({ length: 72 }, (_, i) => {
    const actual = kind === 'pv_generation' ? pvKw(i) : demandKw(i)
    const forecasted = round1(actual * (1 + 0.06 * Math.sin(i / 3)))
    return {
      timestamp: new Date(START + i * HOUR).toISOString().replace('.000Z', 'Z'),
      actual,
      forecasted,
      p10: round1(forecasted * 0.88),
      p90: round1(forecasted * 1.12),
    }
  })
  return {
    metrics: { mape: 6.4, rmse: 18.2, mae: 12.7 },
    chartData: [],
    forecastRows,
    rawOutput: 'LightGBM — 30 d validation window',
  }
}

type ExperimentRow = Record<string, unknown> & { id: number; status: string; service: string }

function row(
  id: number,
  name: string,
  service: 'optimisation' | 'forecasting',
  status: 'completed' | 'running' | 'queued' | 'failed',
  results: ExperimentResults | null,
  extra: Record<string, unknown> = {},
): ExperimentRow {
  const created = new Date(START + 60 * 24 * HOUR + id * 7 * 60_000).toISOString()
  return {
    id,
    name,
    workspace_id: 1,
    environment_id: 12,
    engine_id: 'metalearn',
    service,
    dataset_id: service === 'forecasting' ? 11 : null,
    target_column: service === 'forecasting' ? 'load_kw' : null,
    covariate_columns: [],
    algorithm_ids: service === 'forecasting' ? ['lightgbm'] : ['metalearn_gurobi_aggregator', 'rule_based_soc'],
    kpi_ids: service === 'forecasting' ? ['mape', 'rmse'] : ['total_cost_eur', 'aggregator_margin_eur', 'grid_import_kwh', 'peak_import_kw'],
    building_ids: [3, 4, 5],
    weather_source: 'open_meteo',
    metalearn_config:
      service === 'optimisation'
        ? { dataset_name: 'metalearn_data_15', buildings: BUILDING_NAMES, episode_time_steps: 96, seconds_per_time_step: 900 }
        : null,
    forecast_type: null,
    forecast_horizon_days: 2,
    model_selection: service === 'forecasting' ? { load: 'LightGBM' } : {},
    status,
    progress_pct: status === 'running' ? 62 : status === 'completed' ? 100 : null,
    logs:
      status === 'queued'
        ? []
        : [
            '[08:00:01] INFO Loading environment Amsterdam-Noord LEC (3 buildings, 630 kW MV connection)',
            '[08:00:02] INFO Loading day-ahead prices and 15-min load/PV profiles (metalearn_data_15)',
            '[08:00:04] INFO Building MILP: 16,128 variables, 22,410 constraints',
            ...(status === 'failed'
              ? ['[08:05:04] WARNING MIP gap still 2.1% at 300 s', '[08:05:04] ERROR Solver timeout after 300 s — no feasible schedule written']
              : status === 'running'
                ? ['[08:00:09] INFO Gurobi: branch-and-bound, gap 3.8%']
                : ['[08:00:41] SUCCESS Gurobi: optimal solution, gap 0.42%', '[08:00:43] INFO Writing 168 hourly dispatch rows']),
          ],
    results,
    error_message: status === 'failed' ? 'Solver timeout after 300 s (gap 2.1%)' : null,
    forecast_source_experiment_id: null,
    forecast_task_id: null,
    task_id: `celery-${id}`,
    created_at: created,
    started_at: created,
    completed_at: status === 'completed' || status === 'failed' ? new Date(Date.parse(created) + 43_000).toISOString() : null,
    duration_sec: status === 'completed' ? 42.6 : status === 'failed' ? 300 : null,
    ...extra,
  }
}

export const experimentRows: ExperimentRow[] = [
  row(1041, 'Amsterdam-Noord LEC — MILP cost optimisation', 'optimisation', 'completed', optimisationResults(1, 5184.2)),
  row(1042, 'Amsterdam-Noord LEC — rule-based baseline', 'optimisation', 'completed', optimisationResults(0.82, 6296.4)),
  row(1043, 'Uppsala Solby — peak shaving', 'optimisation', 'completed', optimisationResults(1.14, 4542.7)),
  row(1044, 'Gent Energiehaven — PV day-ahead forecast', 'forecasting', 'completed', forecastResults('pv_generation'), { forecast_type: 'pv_generation' }),
  row(1045, 'Amsterdam-Noord LEC — demand forecast', 'forecasting', 'completed', forecastResults('electric_demand'), { forecast_type: 'electric_demand' }),
  row(1046, 'Amsterdam-Noord LEC — heat pump flexibility', 'optimisation', 'running', null),
  row(1047, 'Eindhoven Strijp-S — CHP dispatch', 'optimisation', 'failed', null),
  row(1048, 'Gent Energiehaven — CO₂-first dispatch', 'optimisation', 'completed', optimisationResults(0.95, 5421.9)),
  row(1049, 'Uppsala Solby — value-stacking', 'optimisation', 'queued', null),
]

/** Run 1041, as it is when the chosen algorithm did not finish. */
export const fallbackRow: ExperimentRow = {
  ...experimentRows[0],
  results: {
    ...optimisationResults(1, 5184.2),
    perAlgorithm: {
      day_ahead_aggregator: {
        status: 'fallback',
        ranAlgorithm: 'rule_based',
        fallbackReason: 'RuntimeError: time limit reached',
        kpis: { total_cost_eur: 5184.2, self_sufficiency_pct: 47.1 },
      },
    },
  },
}

const rowsById = new Map(experimentRows.map((r) => [r.id, r]))

/** Routes list, detail, results and explanations requests for `/api/v1/experiments`. */
export function experimentsApi(rows: ExperimentRow[] = experimentRows) {
  const byId = new Map(rows.map((r) => [r.id, r]))
  return (url: string) => {
    const match = /\/experiments\/(\d+)(?:\/(results|explanations))?/.exec(url)
    if (!match) return rows
    const exp = byId.get(Number(match[1]))
    if (!exp) return { status: 404, body: { detail: 'Experiment not found' } }
    if (match[2] === 'explanations') return []
    if (match[2] === 'results') {
      return exp.status === 'completed' ? exp.results : { status: 409, body: { detail: 'Results not ready' } }
    }
    return exp
  }
}

/* ── Camel-case Experiment (for components that take it as a prop) ─────── */

export function experimentFixture(id = 1041): Experiment {
  const r = rowsById.get(id) ?? experimentRows[0]
  const mc = r.metalearn_config as { dataset_name: string; buildings: string[]; episode_time_steps: number; seconds_per_time_step: number } | null
  return {
    id: r.id,
    name: r.name as string,
    environmentId: 12,
    environmentName: 'Amsterdam-Noord LEC',
    engineId: 'metalearn',
    engineName: 'MetaLearn MILP (Gurobi)',
    service: r.service as Experiment['service'],
    datasetId: r.dataset_id as number | null,
    targetColumn: null,
    baselineColumn: null,
    covariateColumns: [],
    algorithmIds: r.algorithm_ids as string[],
    kpiIds: r.kpi_ids as string[],
    buildingIds: [3, 4, 5],
    optimizationScope: 'all',
    weatherSource: 'open_meteo',
    metalearnConfig: mc
      ? { datasetName: mc.dataset_name, buildings: mc.buildings, episodeTimeSteps: mc.episode_time_steps, secondsPerTimeStep: mc.seconds_per_time_step }
      : null,
    forecastHorizonDays: 2,
    status: r.status as Experiment['status'],
    progressPct: r.progress_pct as number | null,
    logs: r.logs as string[],
    results: r.results as ExperimentResults | null,
    errorMessage: r.error_message as string | null,
    createdAt: r.created_at as string,
    completedAt: r.completed_at as string | null,
    durationSec: r.duration_sec as number | null,
  }
}

/* ── Environments, buildings, assets, engines ──────────────────────────── */

const environments: Environment[] = [
  {
    id: 12,
    name: 'Amsterdam-Noord LEC',
    description: 'Renewable energy community on a shared 630 kW MV connection.',
    environment_type: 'LEC',
    status: 'PUBLISHED',
    country: 'NL',
    latitude: 52.4,
    longitude: 4.92,
    metadata: null,
    created_at: '2026-01-10T09:00:00Z',
    updated_at: '2026-09-20T15:30:00Z',
  },
  {
    id: 15,
    name: 'Befo Uppsala Solby',
    description: 'Cold-climate housing cooperative with ground-source heat pumps.',
    environment_type: 'LEC',
    status: 'PUBLISHED',
    country: 'SE',
    latitude: 59.86,
    longitude: 17.64,
    metadata: null,
    created_at: '2026-02-02T09:00:00Z',
    updated_at: '2026-09-18T11:00:00Z',
  },
]

function building(id: number, name: string, building_type: string, floor_area_m2: number): Building {
  return {
    id,
    name,
    building_type,
    floor_area_m2,
    num_floors: 5,
    construction_year: 1998,
    height_m: 16,
    latitude: 52.4,
    longitude: 4.92,
    is_energy_hub: id === 3,
    connected_to_network: true,
    heating_demand_kwh_m2_yr: 85,
    cooling_demand_kwh_m2_yr: 6,
    electricity_demand_kwh_m2_yr: 42,
    environment_id: 12,
  }
}

const buildings: Building[] = [
  building(3, BUILDING_NAMES[0], 'RESIDENTIAL', 6400),
  building(4, BUILDING_NAMES[1], 'RESIDENTIAL', 5900),
  building(5, BUILDING_NAMES[2], 'EDUCATION', 3100),
]

function asset(id: number, name: string, asset_type: string, capacity_kw: number, building_id: number, storage_kwh: number | null = null): Asset {
  return { id, name, asset_type, capacity_kw, storage_kwh, efficiency: storage_kwh ? 0.92 : null, environment_id: 12, building_id }
}

const assetsByBuilding: Record<number, Asset[]> = {
  3: [asset(101, 'Rooftop PV', 'SOLAR_PV', 180, 3), asset(102, 'Community BESS', 'BATTERY', 250, 3, 500)],
  4: [asset(103, 'Heat pump cluster', 'HEAT_PUMP', 120, 4), asset(104, 'EV chargers', 'EV_CHARGER', 132, 4)],
  5: [asset(105, 'School PV', 'SOLAR_PV', 90, 5)],
}

const engines = [
  { id: 'metalearn', name: 'MetaLearn MILP (Gurobi)', description: 'Aggregator MILP scheduler', license_status: 'licensed' },
  { id: 'rule_based', name: 'Rule-based SoC', description: 'Heuristic baseline', license_status: null },
]

/** Full mock API for the demonstration screens. Order matters: specific keys first. */
export function demonstrationsMockApi(rows: ExperimentRow[] = experimentRows) {
  return {
    '/api/v1/experiments': experimentsApi(rows),
    '/buildings': buildings,
    '/assets?building_id=': (url: string) =>
      assetsByBuilding[Number(new URL(url, window.location.origin).searchParams.get('building_id'))] ?? [],
    '/api/v1/environments': environments,
    '/api/v1/engines': engines,
  }
}

/** Resets the feature store around a story; `patch` seeds cross-view state. */
export function seedDemonstrationsStore(patch: Partial<ExperimentsV2State> = {}) {
  return () => {
    useExperimentsV2.setState(useExperimentsV2.getInitialState(), true)
    useExperimentsV2.setState(patch)
    return () => {
      useExperimentsV2.setState(useExperimentsV2.getInitialState(), true)
    }
  }
}

export { dispatchRows }
