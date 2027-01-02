/**
 * Hourly TROEF runs: calendar labels for a simulated year and the configuration a run was solved with
 * (year, battery, SoC band), read from the run's metadata snapshot.
 */

import type { EnvironmentRun } from '@/lib/api'
import { formatNumber } from '@/lib/formatters'
import { batteryWasResetDaily, extractTroefSimResult, isCommunityResult, type TroefSeries } from '@/lib/visualization-utils'

const MONTH_ABBR = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']
const HOUR_MS = 3_600_000

/** Year TROEF simulates when a simulation row has none (backend `map_metadata_to_runtime_input`). */
export const DEFAULT_SIMULATION_YEAR = 2025

/** Year community runs always used before they read the year of the experiment. */
const OLD_COMMUNITY_YEAR = 2024

/**
 * Labels ("Jan 01 00:00") for `hours` hourly samples from midnight on 1 January of `year`. TROEF runs
 * start there, so sample h is 1 January + h hours; in a leap year 8 760 samples end on 30 December.
 */
export function hourlyLabels(year: number, hours = 8760): string[] {
  if (!Number.isFinite(hours) || hours <= 0) return []
  const count = Math.floor(hours)
  if (count <= 0) return []

  const safeYear = Number.isFinite(year) ? Math.trunc(year) : DEFAULT_SIMULATION_YEAR
  const rawStart = Date.UTC(safeYear, 0, 1)
  const start = Number.isFinite(rawStart) ? rawStart : Date.UTC(DEFAULT_SIMULATION_YEAR, 0, 1)

  return Array.from({ length: count }, (_, hour) => {
    const date = new Date(start + hour * HOUR_MS)
    const day = String(date.getUTCDate()).padStart(2, '0')
    const clock = String(date.getUTCHours()).padStart(2, '0')
    return `${MONTH_ABBR[date.getUTCMonth()]} ${day} ${clock}:00`
  })
}

/** What an hourly run needs besides its series: where hour 0 falls and the battery it dispatched. */
interface HourlyRunConfig {
  /** Simulated year; hour 0 is midnight on 1 January. */
  year: number
  /** Energy at 100 % SoC (kWh); 0 when the run had no battery. */
  batteryCapacityKwh: number
  /** SoC band the run dispatched within (%); null when its simulation row does not say. */
  socMinPct: number | null
  socMaxPct: number | null
  /** Most the grid connection of the building, or of the whole community, may carry (kW); null when not recorded. */
  gridLimitKw: number | null
  /** `soc` samples are a 0–1 fraction (TROEF MILP) or stored energy in kWh (engine AI dispatch). */
  socUnit: 'fraction' | 'kwh'
}

/** Which stored result an hourly run was read from. */
export interface HourlyRunSource {
  environmentId: number
  runId: number
  simulationId: string
}

/** One line of what a community run was calculated with; `caution` marks data that is not the user's own. */
export interface DataUsedItem {
  label: string
  value: string
  caution?: boolean
}

export interface HourlyRun {
  source: HourlyRunSource
  /** Always has demand: a result without it is not an hourly run. */
  series: TroefSeries & { demand: number[] }
  config: HourlyRunConfig
  /** The inputs that were the demo site's sample files ("demand and PV"); null when none were. */
  sampleInputs: string | null
  /** The site had no PV file, so the run counted PV as zero. */
  withoutPvFile: boolean
  /** The run used the older calculation that reset the battery every day. */
  batteryResetDaily: boolean
  /** What a community run was calculated with; null for a building run. */
  dataUsed: DataUsedItem[] | null
}

function isPlainObject(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === 'object' && !Array.isArray(value)
}

function finiteNumber(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value : null
}

/** `hidden_fields.data_used` of a community run (backend `execute_lec_run`) as lines to show. */
function describeDataUsed(stored: unknown, year: number): DataUsedItem[] {
  const items: DataUsedItem[] = [{ label: 'Year', value: String(year) }]
  if (!isPlainObject(stored)) {
    items.push({
      label: 'Demand',
      value: `not recorded by this older run; buildings without ${year} data used a sample load`,
      caution: true,
    })
    return items
  }

  const buildings = Array.isArray(stored.buildings) ? stored.buildings.filter(isPlainObject) : []
  const names = (key: string, value: string) =>
    buildings
      .filter((building) => building[key] === value)
      .map((building) => {
        const otherYears = key === 'pv' && Array.isArray(building.pv_other_years) ? building.pv_other_years : []
        return otherYears.length > 0 ? `${building.name} (stored PV is for ${otherYears.join(', ')})` : String(building.name)
      })
      .join(', ')
  if (buildings.length > 0) {
    const sampleLoad = names('demand', 'sample')
    const estimatedPv = names('pv', 'estimated')
    const withoutPv = names('pv', 'none')
    if (names('demand', 'stored')) items.push({ label: 'Uploaded demand', value: names('demand', 'stored') })
    if (sampleLoad) items.push({ label: 'Sample load', value: sampleLoad, caution: true })
    if (names('pv', 'stored')) items.push({ label: 'Uploaded PV', value: names('pv', 'stored') })
    if (estimatedPv) items.push({ label: 'Estimated PV', value: estimatedPv, caution: true })
    if (withoutPv) items.push({ label: 'No PV', value: withoutPv })
  }

  const groupLimit = finiteNumber(stored.group_limit_kw)
  if (groupLimit != null) items.push({ label: 'Group limit', value: `${formatNumber(groupLimit, 0)} kW` })
  const buildingLimit = finiteNumber(stored.building_limit_kw)
  items.push({
    label: 'Building limits and batteries',
    value:
      stored.network === 'saved'
        ? 'from the saved network table'
        : `${buildingLimit != null ? `${formatNumber(buildingLimit, 0)} kW each (default)` : 'default'}, batteries from the buildings`,
  })
  const notCounted = Array.isArray(stored.batteries_not_counted) ? stored.batteries_not_counted.join(', ') : ''
  if (notCounted) items.push({ label: 'Battery not counted', value: `${notCounted} (in no building)`, caution: true })
  return items
}

/**
 * One simulation's hourly result from a run plus the configuration it was solved with: the simulation
 * row in the run's metadata snapshot (what the backend read), else `fallbackRow` (the environment's
 * current row). Null when the run holds no hourly samples for `rowId`.
 */
export function extractHourlyRun(
  run: EnvironmentRun,
  rowId: string,
  fallbackRow?: Record<string, unknown> | null,
): HourlyRun | null {
  const result = extractTroefSimResult(run.result_summary, rowId)
  const demand = result?.series.demand
  if (!result || !Array.isArray(demand) || demand.length === 0) {
    return null
  }

  const snapshotRows = run.input_metadata_snapshot?.simulation_rows
  const snapshotRow = Array.isArray(snapshotRows)
    ? (snapshotRows as unknown[]).find(
        (candidate): candidate is Record<string, unknown> =>
          isPlainObject(candidate) && Object.hasOwn(candidate, 'id') && candidate.id === rowId,
      )
    : undefined
  const row = snapshotRow ?? (isPlainObject(fallbackRow) ? fallbackRow : null)
  const read = (key: string): number | null => {
    if (!row || !Object.hasOwn(row, key)) return null
    const raw = row[key]
    const value = typeof raw === 'string' && raw.trim() !== '' ? Number(raw) : raw
    return typeof value === 'number' && Number.isFinite(value) ? value : null
  }
  // Row limits are percentages (20.00) or fractions (0.2); the backend reads anything above 1 as percent.
  const percent = (key: string): number | null => {
    const value = read(key)
    if (value == null || value < 0) return null
    const pct = value > 1 ? value : value * 100
    if (!Number.isFinite(pct) || pct < 0 || pct > 100) return null
    return pct === 0 ? 0 : pct
  }
  const scale = read('batteryScale')
  const capacity = read('batteryCapacity')
  const kpiCap = result.kpis.cap
  // A community run takes its batteries, SoC limits and data from the community, not from the experiment row.
  const community = isCommunityResult(result)
  const rowCap =
    !community && scale != null && capacity != null && scale >= 0 && capacity >= 0
      ? scale * capacity
      : 0
  const rawCapacity =
    typeof kpiCap === 'number' && Number.isFinite(kpiCap) && kpiCap > 0
      ? kpiCap
      : rowCap
  const batteryCapacityKwh =
    Number.isFinite(rawCapacity) && rawCapacity > 0 ? rawCapacity : 0
  const hiddenFields = isPlainObject(result.hidden_fields) ? result.hidden_fields : null
  const socUnit =
    hiddenFields && Object.hasOwn(hiddenFields, 'algorithm') && hiddenFields.algorithm === 'ai_dispatch'
      ? 'kwh'
      : 'fraction'

  const hidden = hiddenFields ?? {}
  const storedYear = isPlainObject(hidden.data_used)
    ? finiteNumber(hidden.data_used.year)
    : finiteNumber(run.input_metadata_snapshot?.sim_year)
  const year = Math.trunc(
    (community ? (storedYear ?? OLD_COMMUNITY_YEAR) : read('year')) ?? DEFAULT_SIMULATION_YEAR,
  )
  const usedPercent = (key: string): number | null => {
    const fraction = finiteNumber(hidden[key])
    return fraction == null ? null : +(fraction * 100).toFixed(2)
  }

  const limit = community
    ? isPlainObject(hidden.data_used) ? finiteNumber(hidden.data_used.group_limit_kw) : null
    : read('powerContract')

  const sampleInputs = [
    result.inputs?.demand?.source === 'sample' ? 'demand' : null,
    result.inputs?.pv?.source === 'sample' ? 'PV' : null,
  ].filter(Boolean)

  return {
    source: { environmentId: run.environment_id, runId: run.id, simulationId: rowId },
    series: { ...result.series, demand },
    sampleInputs: sampleInputs.length > 0 ? sampleInputs.join(' and ') : null,
    withoutPvFile: result.inputs?.pv?.source === 'none',
    batteryResetDaily: batteryWasResetDaily(result),
    dataUsed: community ? describeDataUsed(hidden.data_used, year) : null,
    config: {
      year,
      // The run's own installed capacity first; the row's scale × capacity is what the backend multiplies.
      batteryCapacityKwh,
      gridLimitKw: limit != null && limit > 0 ? limit : null,
      socMinPct: community ? usedPercent('soc_min') : percent('socMin'),
      socMaxPct: community ? usedPercent('soc_max') : percent('socMax'),
      socUnit,
    },
  }
}
