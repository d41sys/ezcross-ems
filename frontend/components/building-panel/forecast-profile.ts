import type { BuildingProfileKind } from '@/lib/api/comparisons'

/** Hours of a full-year profile: what the building profile upload accepts. */
export const ANNUAL_HOURS = 8760

const HOUR_MS = 3_600_000
const WALL_CLOCK = /^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})(?::(\d{2}))?/

const VALUE_HEADER: Record<BuildingProfileKind, string> = { demand: 'demand_kW', pv: 'generation_kW' }

export type ForecastProfile = { ok: true; csv: string; year: number; hours: number } | { ok: false; reason: string }

interface ForecastRow {
  timestamp: string
  forecasted: number
}

/**
 * The CSV a forecast run's values make for a building profile upload, or why they cannot be one.
 * The run's own hourly values are used as they are: a run whose horizon is shorter than the year,
 * or that has gaps, is refused, never padded or repeated. Timestamps keep their wall-clock time.
 */
export function forecastToProfileCsv(rows: readonly ForecastRow[], kind: BuildingProfileKind): ForecastProfile {
  if (rows.length === 0) return { ok: false, reason: 'This run has no forecast values.' }

  const lines = [`timestamp,${VALUE_HEADER[kind]}`]
  let previous: number | null = null
  let first = ''
  for (const row of rows) {
    const match = WALL_CLOCK.exec(row.timestamp)
    if (!match || match[5] !== '00' || (match[6] ?? '00') !== '00') {
      return { ok: false, reason: 'The forecast is not an hourly series.' }
    }
    const [year, month, day, hour] = [match[1], match[2], match[3], match[4]].map(Number)
    const at = Date.UTC(year, month - 1, day, hour)
    if (previous !== null && at - previous !== HOUR_MS) {
      return { ok: false, reason: 'The forecast has gaps or repeated hours, so it is not one continuous hourly series.' }
    }
    if (!Number.isFinite(row.forecasted) || row.forecasted < 0) {
      return { ok: false, reason: 'The forecast has negative or missing values; profiles must be non-negative.' }
    }
    previous = at
    if (!first) first = row.timestamp
    lines.push(`${match[1]}-${match[2]}-${match[3]} ${match[4]}:00:00,${row.forecasted.toFixed(6)}`)
  }

  if (rows.length !== ANNUAL_HOURS) {
    return {
      ok: false,
      reason: `The run covers ${rows.length.toLocaleString('en-US')} h; an annual profile needs ${ANNUAL_HOURS.toLocaleString('en-US')} consecutive hours.`,
    }
  }
  if (!/^\d{4}-01-01[T ]00:00/.test(first)) {
    return { ok: false, reason: 'An annual profile has to start on 1 January at 00:00.' }
  }
  return { ok: true, csv: `${lines.join('\n')}\n`, year: Number(first.slice(0, 4)), hours: rows.length }
}
