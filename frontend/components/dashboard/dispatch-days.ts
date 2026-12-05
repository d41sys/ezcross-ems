/** One calendar day of a dispatch series: the samples `[from, to)` and, when the series says so, which day it is. */
export interface DispatchDay {
  from: number
  to: number
  /** "Tue, 06 May 2025" or "Tue 06 May" from the stamps; `null` when the series carries only a clock, so the caller counts. */
  title: string | null
  /** Local calendar date when the series carries a dated stamp; omitted for clock-only synthetic days. */
  date?: Date
}

/** What a dispatch row may say about its time; the rows are stored loosely and not every engine writes every field. */
interface Row {
  t?: unknown
  timeStep?: unknown
  timestamp?: unknown
  validTime?: unknown
}

const ISO_DAY = /^(\d{4})-(\d{2})-(\d{2})/
const CLOCK = /(\d{1,2}):(\d{2})\s*$/
const DATED_CLOCK = /^(.*\S)\s+\d{1,2}:\d{2}\s*$/

const minutesOf = (label: string) => {
  const match = label.match(CLOCK)
  return match ? Number(match[1]) * 60 + Number(match[2]) : null
}

const isoStamp = (value: unknown) => (typeof value === 'string' && ISO_DAY.test(value) ? value : null)

/**
 * Where each day of a dispatch series starts, read from what the rows carry, strongest first:
 *  1. an ISO stamp in `timestamp`, `validTime` or `t` (the date in the stamp's own offset),
 *  2. a date inside the `t` label ("Mon 05 May 07:00"),
 *  3. the solver's `timeStep` against the cadence the `t` clock steps at (96 steps of 15 min make a day),
 *  4. the `t` clock running back to an earlier time (23:45 then 00:00), which is how the optimiser's own
 *     `HH:MM` labels wrap.
 * A series with no clock at all is one day. Rows are taken in order; a day is a run of rows with one key, and its
 * title is formatted once, when the day starts.
 */
export function splitDispatchDays(rows: readonly Row[]): DispatchDay[] {
  if (rows.length === 0) return []
  const label = (row: Row) => (typeof row.t === 'string' ? row.t : '')
  const firstStep = minutesOf(label(rows[0]))
  const secondStep = rows.length > 1 ? minutesOf(label(rows[1])) : null
  const cadence = firstStep != null && secondStep != null ? (secondStep - firstStep + 1440) % 1440 : 0
  const perDay = cadence > 0 && 1440 % cadence === 0 ? 1440 / cadence : 0

  const days: DispatchDay[] = []
  let currentKey: string | null = null
  let rolled = 0
  let previous: number | null = null
  for (let i = 0; i < rows.length; i++) {
    const row = rows[i]
    const t = label(row)
    // `stamp` is an ISO stamp, `prefix` the date part of a dated label; at most one is set, and only a new day reads its title from it.
    let key: string
    const stamp = isoStamp(row.timestamp) ?? isoStamp(row.validTime) ?? isoStamp(row.t)
    const prefix = stamp ? null : (t.match(DATED_CLOCK)?.[1] ?? null)
    if (stamp) {
      key = stamp.slice(0, 10)
    } else if (prefix != null) {
      key = prefix
    } else if (perDay > 0 && typeof row.timeStep === 'number' && Number.isFinite(row.timeStep)) {
      key = String(Math.floor(row.timeStep / perDay))
    } else {
      const minutes = minutesOf(t)
      if (minutes != null) {
        if (previous != null && minutes < previous) rolled++
        previous = minutes
      }
      key = `roll:${rolled}`
    }
    if (key === currentKey) days[days.length - 1].to = i + 1
    else {
      currentKey = key
      const parsedDate = stamp ? isoDate(stamp) : parsePrefixDate(prefix)
      days.push({ from: i, to: i + 1, title: stamp ? isoTitle(stamp) : prefix, ...(parsedDate ? { date: parsedDate } : {}) })
    }
  }
  return days
}

function isoDate(stamp: string): Date | null {
  const [, y, m, d] = stamp.match(ISO_DAY) ?? []
  if (!y) return null
  // A local date built from the stamp's own digits: no timezone shift can move it.
  return new Date(Number(y), Number(m) - 1, Number(d))
}

function parsePrefixDate(prefix: string | null): Date | null {
  if (!prefix || !/\b\d{4}\b/.test(prefix)) return null
  const ms = Date.parse(prefix)
  if (!Number.isFinite(ms)) return null
  const d = new Date(ms)
  return new Date(d.getFullYear(), d.getMonth(), d.getDate())
}

function isoTitle(stamp: string): string | null {
  const date = isoDate(stamp)
  if (!date) return null
  return date.toLocaleDateString('en-GB', {
    weekday: 'short',
    day: '2-digit',
    month: 'short',
    year: 'numeric',
  })
}

/** True when two Date instances represent the same local calendar day. */
export function sameCalendarDay(a: Date, b: Date): boolean {
  return a.getFullYear() === b.getFullYear() && a.getMonth() === b.getMonth() && a.getDate() === b.getDate()
}

/** The label of a sample inside its day: "Mon 05 May 07:00" or "2025-05-05T07:00:00" reads "07:00" once the day is named beside the chart. */
export function clockOf(label: string) {
  const iso = label.match(/^\d{4}-\d{2}-\d{2}[T ](\d{2}:\d{2})/)
  if (iso) return iso[1]
  return DATED_CLOCK.test(label) ? label.match(CLOCK)![0].trim() : label
}
