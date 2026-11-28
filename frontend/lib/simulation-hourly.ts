/**
 * Hourly TROEF runs: calendar labels for a simulated year and the configuration a run was solved with
 * (year, battery, SoC band), read from the run's metadata snapshot.
 */

import type { EnvironmentRun } from '@/lib/api'
import { extractTroefSimResult, type TroefSeries } from '@/lib/visualization-utils'

const MONTH_ABBR = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']
const HOUR_MS = 3_600_000

/**
 * Labels ("Jan 01 00:00") for `hours` hourly samples from midnight on 1 January of `year`. TROEF runs
 * start there, so sample h is 1 January + h hours; in a leap year 8 760 samples end on 30 December.
 */
export function hourlyLabels(year: number, hours = 8760): string[] {
  const start = Date.UTC(year, 0, 1)
  return Array.from({ length: hours }, (_, hour) => {
    const date = new Date(start + hour * HOUR_MS)
    const day = String(date.getUTCDate()).padStart(2, '0')
    const clock = String(date.getUTCHours()).padStart(2, '0')
    return `${MONTH_ABBR[date.getUTCMonth()]} ${day} ${clock}:00`
  })
}

/** Year TROEF simulates when a simulation row has none (backend `map_metadata_to_runtime_input`). */
export const DEFAULT_SIMULATION_YEAR = 2025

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

export interface HourlyRun {
  series: TroefSeries
  config: HourlyRunConfig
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
  if (!result || !(result.series.demand?.length > 0)) return null

  const snapshotRows = run.input_metadata_snapshot?.simulation_rows
  const snapshotRow = Array.isArray(snapshotRows)
    ? (snapshotRows as Array<Record<string, unknown> | null>).find((row) => row?.id === rowId)
    : undefined
  const row = snapshotRow ?? fallbackRow ?? null
  const read = (key: string): number | null => {
    const raw = row?.[key]
    const value = typeof raw === 'string' && raw.trim() !== '' ? Number(raw) : raw
    return typeof value === 'number' && Number.isFinite(value) ? value : null
  }
  // Row limits are percentages (20.00) or fractions (0.2); the backend reads anything above 1 as percent.
  const percent = (key: string): number | null => {
    const value = read(key)
    return value == null ? null : value > 1 ? value : value * 100
  }
  const scale = read('batteryScale')
  const capacity = read('batteryCapacity')

  return {
    series: result.series,
    config: {
      year: Math.trunc(read('year') ?? DEFAULT_SIMULATION_YEAR),
      // The run's own installed capacity first; the row's scale × capacity is what the backend multiplies.
      batteryCapacityKwh: result.kpis.cap > 0 ? result.kpis.cap : scale != null && capacity != null ? scale * capacity : 0,
      socMinPct: percent('socMin'),
      socMaxPct: percent('socMax'),
      socUnit: result.hidden_fields?.algorithm === 'ai_dispatch' ? 'kwh' : 'fraction',
    },
  }
}
