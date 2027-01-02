/**
 * Schedule-specific label helpers (cron → human, interval, next run).
 * Pure functions; generic date/duration formatting lives in `@/lib/formatters`.
 */
import { formatDateTime } from '@/lib/formatters'

const DAYS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat']

const UNITS: [number, string, string][] = [
  [86_400, 'day', 'days'],
  [3600, 'hour', 'h'],
  [60, 'minute', 'min'],
]

const isInt = (s: string) => /^\d+$/.test(s)

/**
 * Human label for common 5-field cron expressions ("Daily at 06:00", "Weekdays at 07:30").
 * Returns null when the expression is not one of the recognised shapes.
 */
export function formatCron(cron: string): string | null {
  const parts = cron.trim().split(/\s+/)
  if (parts.length !== 5) return null
  const [min, hour, dom, mon, dow] = parts
  if (!isInt(min)) return null
  if (hour === '*' && dom === '*' && mon === '*' && dow === '*') {
    return `Hourly at :${min.padStart(2, '0')}`
  }
  if (!isInt(hour)) return null
  const time = `${hour.padStart(2, '0')}:${min.padStart(2, '0')}`
  if (mon !== '*') return null
  if (dom === '*') {
    if (dow === '*') return `Daily at ${time}`
    if (dow === '1-5') return `Weekdays at ${time}`
    if (/^\d(,\d)*$/.test(dow)) {
      return `Every ${dow.split(',').map((d) => DAYS[Number(d) % 7]).join(', ')} at ${time}`
    }
    return null
  }
  if (isInt(dom) && dow === '*') return `Monthly on day ${dom} at ${time}`
  return null
}

/**
 * An interval in the largest unit that fits a whole number of times ("Every 90 min").
 */
export function formatInterval(seconds: number | null): string {
  if (!seconds) return 'Not set'
  const [unit, one, many] = UNITS.find(([size]) => seconds % size === 0) ?? [1, 'second', 's']
  return seconds === unit ? `Every ${one}` : `Every ${seconds / unit} ${many}`
}

/**
 * Formats next scheduled execution relative to current time.
 */
export function formatNextRun(iso: string | null): string {
  if (!iso) return 'Not planned'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return 'Unknown'
  const diffMs = d.getTime() - Date.now()
  if (diffMs < 0) return 'Due now'
  if (diffMs < 60_000) return 'In < 1 min'
  if (diffMs < 3_600_000) return `In ${Math.round(diffMs / 60_000)} min`
  if (diffMs < 86_400_000) return `In ${Math.round(diffMs / 3_600_000)} h`
  return formatDateTime(d, 'short')
}
