import type {
  BatteryFlows,
  Building,
  BuildingProfileSummary,
  ComparisonDispatch,
  ComparisonSummary,
  Environment,
  EnvironmentRun,
  Scenario,
  TroefRunResultSummary,
} from '@/lib/api'
import type { SimulationRow } from '@/types/environment-metadata'
import type { MockApi } from '../../../.storybook/harness'

/**
 * Deterministic fixtures for the visualization feature: "De Kolk" apartment
 * block in Utrecht (NL) with 120 kWp rooftop PV and a 200 kWh / 100 kW BESS.
 */

export const ENV_ID = 7
const BUILDING_ID = 31
const COMPARISON_ID = 501

const HOURS = 8760
const YEAR_START = Date.UTC(2025, 0, 1)

function round1(value: number): number {
  return Math.round(value * 10) / 10
}

function demandKw(h: number): number {
  const day = Math.floor(h / 24)
  const hour = h % 24
  const seasonal = 1 + 0.3 * Math.cos((2 * Math.PI * (day - 15)) / 365)
  return round1(38 * seasonal * (0.55 + 0.3 * Math.sin((Math.PI * (hour - 6)) / 12) + 0.5 * Math.exp(-((hour - 19) ** 2) / 6)))
}

function pvKw(h: number, kwp: number): number {
  const day = Math.floor(h / 24)
  const hour = h % 24
  const dayLength = 12 + 4.3 * Math.sin((2 * Math.PI * (day - 80)) / 365)
  const sunrise = 12.5 - dayLength / 2
  if (hour < sunrise || hour > sunrise + dayLength) return 0
  const peak = 0.45 + 0.35 * Math.sin((2 * Math.PI * (day - 80)) / 365)
  return round1(kwp * peak * Math.sin((Math.PI * (hour - sunrise)) / dayLength) * (0.72 + 0.28 * Math.abs(Math.sin(day * 1.7))))
}

/** Simple greedy BESS dispatch so the TROEF series are self-consistent. */
function troefSeries(kwp: number, capacityKwh: number, powerKw: number) {
  const demand: number[] = []
  const pv: number[] = []
  const gridImport: number[] = []
  const gridExport: number[] = []
  const charge: number[] = []
  const discharge: number[] = []
  const soc: number[] = []
  const netLoad: number[] = []
  let energy = capacityKwh * 0.5
  for (let h = 0; h < HOURS; h++) {
    const d = demandKw(h)
    const p = pvKw(h, kwp)
    const surplus = p - d
    const c = surplus > 0 ? Math.min(surplus, powerKw, capacityKwh * 0.9 - energy) : 0
    const x = surplus < 0 ? Math.min(-surplus, powerKw, energy - capacityKwh * 0.2) : 0
    const chargeKw = round1(Math.max(0, c))
    const dischargeKw = round1(Math.max(0, x))
    energy += chargeKw * 0.95 - dischargeKw / 0.95
    demand.push(d)
    pv.push(p)
    charge.push(chargeKw)
    discharge.push(dischargeKw)
    gridImport.push(round1(Math.max(0, d - p - dischargeKw + chargeKw)))
    gridExport.push(round1(Math.max(0, p - d - chargeKw + dischargeKw)))
    soc.push(Math.round((energy / capacityKwh) * 1000) / 1000)
    netLoad.push(round1(d - p))
  }
  return {
    demand,
    pv,
    grid_import: gridImport,
    grid_export: gridExport,
    battery_charge: charge,
    battery_discharge: discharge,
    soc,
    net_load: netLoad,
  }
}

/* ── Environment + TROEF runs ──────────────────────────────────────────── */

function simulationRow(id: string, description: string, pvFactor: string, batteryCapacity: string, batteryRate: string): SimulationRow {
  return {
    id,
    description,
    year: '2025',
    isThermal: '0',
    retrofitPackage: 'basecase',
    retrofitParameters: '',
    pvFactor,
    batteryCapacity,
    batteryScale: '1.00',
    batteryCycle: '1',
    batteryUse: '100',
    batteryRate,
    socMin: '20.00',
    socMax: '90.00',
    socLast: '50.00',
    powerContract: '100.00',
    chargeEff: '95.00',
    dischargeEff: '95.00',
    status: 'completed',
  }
}

const environment: Environment = {
  id: ENV_ID,
  name: 'De Kolk — Utrecht',
  description: '48-unit apartment block with rooftop PV and community battery',
  environment_type: 'BUILDING',
  status: 'PUBLISHED',
  country: 'NL',
  latitude: 52.0907,
  longitude: 5.1214,
  metadata: {
    building_info: {
      name: 'De Kolk',
      groupBuildingId: 'NL-UT-031',
      address: 'Kolkstraat 12, Utrecht',
      useThermalDemand: false,
      parameterFileName: '',
      weatherAddress: 'Utrecht, NL',
      retrofitPackage: 'basecase',
      retrofitParameters: '',
    },
    simulation_rows: [
      simulationRow('sim-1', 'PV 120 kWp + BESS 200 kWh', '1.00', '200.00', '100.00'),
      simulationRow('sim-2', 'PV 180 kWp + BESS 400 kWh', '1.50', '400.00', '150.00'),
    ],
    visualization_run: {
      algorithm: 'troef_milp',
      selectedKpis: ['SC', 'SS', 'BESS', 'FP', 'Cap', 'Cost'],
      selectedIds: ['sim-1', 'sim-2'],
    },
  },
  created_at: '2026-06-02T09:00:00Z',
  updated_at: '2026-09-18T14:20:00Z',
}

const resultSummary: TroefRunResultSummary = {
  'sim-1': {
    kpis: { sc: 0.742, ss: 0.386, bess: 0.611, fp: 0.284, cap: 200, cost: 18_420.55 },
    series: troefSeries(120, 200, 100),
    soc_start: 0.5,
    hidden_fields: {},
  },
  'sim-2': {
    kpis: { sc: 0.668, ss: 0.521, bess: 0.547, fp: 0.412, cap: 400, cost: 15_987.1 },
    series: troefSeries(180, 400, 150),
    soc_start: 0.5,
    hidden_fields: {},
  },
}

/** Runs snapshot the environment metadata they were solved with, like `handlePlot` sends it: the rows' year and battery. */
function run(id: number, algorithm: string, createdAt: string, summary: TroefRunResultSummary | null, status: EnvironmentRun['status'] = 'COMPLETED'): EnvironmentRun {
  return {
    id,
    environment_id: ENV_ID,
    status,
    algorithm,
    selected_simulation_ids: ['sim-1', 'sim-2'],
    input_metadata_snapshot: environment.metadata as Record<string, unknown>,
    result_summary: summary,
    error_message: status === 'FAILED' ? 'HiGHS: infeasible — SoC bounds conflict with contract power' : null,
    celery_task_id: null,
    started_at: createdAt,
    completed_at: status === 'COMPLETED' ? createdAt : null,
    created_at: createdAt,
    updated_at: createdAt,
  }
}

/** Different run → swap the two simulation results so the compare view shows real differences. */
const swappedSummary: TroefRunResultSummary = { 'sim-1': resultSummary['sim-2'], 'sim-2': resultSummary['sim-1'] }
const rulebasedSummary: TroefRunResultSummary = {
  'sim-1': { ...resultSummary['sim-1'], kpis: { sc: 0.701, ss: 0.352, bess: 0.498, fp: 0.221, cap: 200, cost: 19_874.3 } },
}

const environmentRuns: EnvironmentRun[] = [
  run(103, 'troef_milp', '2026-09-18T14:10:00Z', resultSummary),
  run(102, 'troef_mpc', '2026-09-17T10:05:00Z', swappedSummary),
  run(101, 'rule_based', '2026-09-15T08:40:00Z', rulebasedSummary),
]

const scenarios: Scenario[] = [
  { id: 11, name: 'Baseline 2025', environment_id: ENV_ID, created_at: '2026-06-02T09:00:00Z', updated_at: '2026-06-02T09:00:00Z' },
]

/* ── Algorithm comparison (rule-based vs MILP vs MPC) ──────────────────── */

const buildings: Building[] = [
  {
    id: BUILDING_ID,
    name: 'De Kolk block A',
    building_type: 'residential',
    floor_area_m2: 4_320,
    num_floors: 6,
    construction_year: 1978,
    height_m: 19.5,
    latitude: 52.0907,
    longitude: 5.1214,
    is_energy_hub: true,
    connected_to_network: true,
    heating_demand_kwh_m2_yr: 92,
    cooling_demand_kwh_m2_yr: 6,
    electricity_demand_kwh_m2_yr: 38,
    environment_id: ENV_ID,
  },
  {
    id: 32,
    name: 'De Kolk block B',
    building_type: 'residential',
    floor_area_m2: 3_180,
    num_floors: 5,
    construction_year: 1981,
    height_m: 16.2,
    latitude: 52.0911,
    longitude: 5.1222,
    is_energy_hub: false,
    connected_to_network: true,
    heating_demand_kwh_m2_yr: 97,
    cooling_demand_kwh_m2_yr: 5,
    electricity_demand_kwh_m2_yr: 36,
    environment_id: ENV_ID,
  },
]

const profilesReady: BuildingProfileSummary[] = [
  { kind: 'demand', year: 2021, row_count: 8760 },
  { kind: 'pv', year: 2021, row_count: 8760 },
]

const TWO_WEEKS = 24 * 14
const comparisonHours = Array.from({ length: TWO_WEEKS }, (_, i) => new Date(YEAR_START + (i + 4 * 24) * 3_600_000).toISOString())
const base = troefSeries(120, 200, 100)
const sliceTwoWeeks = (values: number[]) => values.slice(96, 96 + TWO_WEEKS)

export const comparisonDispatch: ComparisonDispatch = {
  timestamps: comparisonHours,
  rule_based: {
    demand: sliceTwoWeeks(base.demand),
    pv: sliceTwoWeeks(base.pv),
    grid_import: sliceTwoWeeks(base.grid_import),
    grid_export: sliceTwoWeeks(base.grid_export),
    // Dispatch SoC is stored energy in kWh; completedComparison has a 200 kWh battery (kWh = % × 2).
    soc: sliceTwoWeeks(base.soc).map(v => round1(v * 200)),
  },
  milp: {
    grid_import: sliceTwoWeeks(base.grid_import).map((v, i) => round1(v * (0.82 + 0.1 * Math.sin(i / 7)))),
    grid_export: sliceTwoWeeks(base.grid_export).map(v => round1(v * 0.7)),
    soc: sliceTwoWeeks(base.soc).map((v, i) => round1(2 * Math.min(90, Math.max(20, v * 100 + 12 * Math.sin((Math.PI * (i % 24)) / 12))))),
  },
  mpc: {
    grid_import: sliceTwoWeeks(base.grid_import).map((v, i) => round1(v * (0.88 + 0.08 * Math.cos(i / 5)))),
    grid_export: sliceTwoWeeks(base.grid_export).map(v => round1(v * 0.78)),
    soc: sliceTwoWeeks(base.soc).map((v, i) => round1(2 * Math.min(90, Math.max(20, v * 100 + 8 * Math.sin((Math.PI * (i % 24)) / 12))))),
  },
}

export const comparisonKpis = {
  ruleBased: { import_kwh: 212_480.4, export_kwh: 41_230.9, peak_kw: 96.3, self_suff_pct: 35.2, self_cons_pct: 70.1 },
  milp: { import_kwh: 188_915.2, export_kwh: 29_877.1, peak_kw: 78.4, self_suff_pct: 42.6, self_cons_pct: 78.9 },
  mpc: { import_kwh: 194_302.7, export_kwh: 33_104.5, peak_kw: 82.9, self_suff_pct: 40.8, self_cons_pct: 76.2 },
}

const completedComparison: ComparisonSummary = {
  id: COMPARISON_ID,
  building_id: BUILDING_ID,
  year: 2021,
  pv_factor: 3,
  bat_capacity_kwh: 200,
  bat_power_kw: 100,
  soc_min: 0.2,
  soc_max: 0.9,
  soc_initial: 0.5,
  charge_efficiency: 0.95,
  discharge_efficiency: 0.95,
  power_contract_kw: 100,
  status: 'COMPLETED',
  task_id: 'celery-6f1a',
  error_message: null,
  rule_based_kpis: comparisonKpis.ruleBased,
  milp_kpis: comparisonKpis.milp,
  mpc_kpis: comparisonKpis.mpc,
  mpc_horizon_hours: 24,
  mpc_step_hours: 4,
  created_at: '2026-09-18T11:00:00Z',
  completed_at: '2026-09-18T11:04:12Z',
  solve_time_s: 251.7,
}

const runningComparison: ComparisonSummary = {
  ...completedComparison,
  id: 502,
  status: 'RUNNING',
  rule_based_kpis: null,
  milp_kpis: null,
  mpc_kpis: null,
  completed_at: null,
  solve_time_s: null,
}

const failedComparison: ComparisonSummary = {
  ...runningComparison,
  id: 503,
  status: 'FAILED',
  error_message: 'MILP solver exceeded 600 s time limit',
}

/** What the backend makes of these runs: their batteries only store surplus PV and only serve the load. */
function batteryFlows(url: string): BatteryFlows {
  const simulationId = new URL(url, 'http://storybook').searchParams.get('simulation_id') ?? ''
  const { battery_charge, battery_discharge } = resultSummary[simulationId].series
  const none = battery_charge.map(() => 0)
  return {
    flows: { pv_to_battery: battery_charge, grid_to_battery: none, battery_to_demand: battery_discharge, battery_to_grid: none },
    reason: null,
    failed_hours: 0,
  }
}

/** Same simulation rows, but nothing has run yet: the visualization page falls back to its monthly preview. */
export const PREVIEW_ENV_ID = 8

/* ── Mock API maps ─────────────────────────────────────────────────────── */

/**
 * Every page of the feature on one Storybook page. Keys are URL substrings and the first
 * match wins, so the bare `/environments/:id` entry must come after its sub-paths.
 */
export const overviewMockApi: MockApi = {
  [`/environments/${ENV_ID}/buildings`]: buildings,
  [`/environments/${ENV_ID}/scenarios`]: scenarios,
  [`/environments/${ENV_ID}/runs/103/battery-flows`]: batteryFlows,
  [`/environments/${ENV_ID}/runs/102`]: environmentRuns[1],
  [`/environments/${ENV_ID}/runs`]: environmentRuns,
  [`/environments/${PREVIEW_ENV_ID}/scenarios`]: [],
  [`/environments/${PREVIEW_ENV_ID}/runs`]: [],
  [`/buildings/${BUILDING_ID}/profiles`]: profilesReady,
  [`/buildings/${BUILDING_ID}/comparisons`]: (_url: string, init?: RequestInit) =>
    init?.method === 'POST' ? runningComparison : [completedComparison, failedComparison],
  [`/comparisons/${COMPARISON_ID}/dispatch`]: comparisonDispatch,
  [`/comparisons/${COMPARISON_ID}`]: completedComparison,
  '/comparisons/503': failedComparison,
  '/scenarios/11/strategies': [],
  [`/environments/${ENV_ID}`]: environment,
  [`/environments/${PREVIEW_ENV_ID}`]: { ...environment, id: PREVIEW_ENV_ID },
}

/** A fresh environment: no simulation rows, scenarios, runs or buildings. */
export const emptyEnvironmentMockApi: MockApi = {
  [`/environments/${ENV_ID}/buildings`]: [],
  [`/environments/${ENV_ID}/scenarios`]: [],
  [`/environments/${ENV_ID}/runs`]: [],
  [`/environments/${ENV_ID}`]: { ...environment, metadata: {} },
}
