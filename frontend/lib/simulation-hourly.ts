/**
 * Hourly TROEF runs: calendar labels for a simulated year and the configuration a run was solved with
 * (year, battery, SoC band), read from the run's metadata snapshot.
 */

import type { EnvironmentRun } from '@/lib/api'
import { batteryWasResetDaily, extractTroefSimResult, type TroefSeries } from '@/lib/visualization-utils'

const MONTH_ABBR = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']
const HOUR_MS = 3_600_000

/** Year TROEF simulates when a simulation row has none (backend `map_metadata_to_runtime_input`). */
export const DEFAULT_SIMULATION_YEAR = 2025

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
  /** `soc` samples are a 0–1 fraction (TROEF MILP) or stored energy in kWh (engine AI dispatch). */
  socUnit: 'fraction' | 'kwh'
}

/** Which stored result an hourly run was read from. */
export interface HourlyRunSource {
  environmentId: number
  runId: number
  simulationId: string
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
}

function isPlainObject(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === 'object' && !Array.isArray(value)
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
  const rowCap =
    scale != null && capacity != null && scale >= 0 && capacity >= 0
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
    config: {
      year: Math.trunc(read('year') ?? DEFAULT_SIMULATION_YEAR),
      // The run's own installed capacity first; the row's scale × capacity is what the backend multiplies.
      batteryCapacityKwh,
      socMinPct: percent('socMin'),
      socMaxPct: percent('socMax'),
      socUnit,
    },
  }
}
