/** Parsing of dates and date ranges typed by hand ("6 Jan 2025", "06/01/2025", "2025-01-06 – 2025-01-12"). */

const MONTHS = ['jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec']

const pad = (n: number) => String(n).padStart(2, '0')

function iso(year: number, month: number, day: number): string | null {
  if (month < 1 || month > 12 || day < 1 || day > 31) return null
  const date = new Date(Date.UTC(year, month - 1, day))
  // Rejects 31 Feb and friends instead of rolling over into the next month.
  if (date.getUTCMonth() !== month - 1) return null
  return `${year}-${pad(month)}-${pad(day)}`
}

const fullYear = (y: number) => (y < 100 ? 2000 + y : y)

/**
 * One typed date as `YYYY-MM-DD`, or null. Numeric dates are read day-first (European): `6/1/2025` is
 * 6 January. A missing year takes `defaultYear`. Weekday names and commas are ignored.
 */
function parseTypedDate(text: string, defaultYear: number): string | null {
  const t = text
    .trim()
    .toLowerCase()
    .replace(/,/g, ' ')
    .replace(/^(mon|tue|wed|thu|fri|sat|sun)[a-z]*\.?\s+/, '')
    .replace(/\s+/g, ' ')
  if (!t) return null

  let m = t.match(/^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})$/)
  if (m) return iso(Number(m[1]), Number(m[2]), Number(m[3]))

  m = t.match(/^(\d{1,2})[-/.](\d{1,2})(?:[-/.](\d{2,4}))?$/)
  if (m) return iso(m[3] ? fullYear(Number(m[3])) : defaultYear, Number(m[2]), Number(m[1]))

  const month = (word: string) => MONTHS.findIndex((name) => word.startsWith(name)) + 1
  m = t.match(/^(\d{1,2})(?:st|nd|rd|th)? ([a-z]+)\.?(?: (\d{2,4}))?$/)
  if (m && month(m[2]) > 0) return iso(m[3] ? fullYear(Number(m[3])) : defaultYear, month(m[2]), Number(m[1]))

  m = t.match(/^([a-z]+)\.? (\d{1,2})(?:st|nd|rd|th)?(?: (\d{2,4}))?$/)
  if (m && month(m[1]) > 0) return iso(m[3] ? fullYear(Number(m[3])) : defaultYear, month(m[1]), Number(m[2]))

  return null
}

/**
 * A typed range: two dates joined by "–", "—", " - ", "to", "→" or "..". One date alone is a
 * one-day range. An end without a year takes the start's year (the next one if it would fall before
 * the start). Returns ordered dates or null.
 */
export function parseTypedRange(text: string, defaultYear: number): { start: string; end: string } | null {
  const parts = text
    .split(/\s*(?:–|—|→|\.\.|\bto\b|\s-\s)\s*/i)
    .map((p) => p.trim())
    .filter(Boolean)
  if (parts.length === 0 || parts.length > 2) return null
  const start = parseTypedDate(parts[0], defaultYear)
  if (!start) return null
  const startYear = Number(start.slice(0, 4))
  let end = parts[1] ? parseTypedDate(parts[1], startYear) : start
  if (!end) return null
  // "30 Dec 2024 – 3 Jan": an end without a year that falls before the start is in the next year.
  if (parts[1] && end < start) {
    const nextYear = parseTypedDate(parts[1], startYear + 1)
    if (nextYear && nextYear !== end) end = nextYear
  }
  return start <= end ? { start, end } : { start: end, end: start }
}

/** `YYYY-MM-DD` → "6 Jan 2025" (what the field shows and what it reads back). */
export function formatTypedDate(date: string): string {
  const [y, m, d] = date.split('-').map(Number)
  return `${d} ${MONTHS[m - 1][0].toUpperCase()}${MONTHS[m - 1].slice(1)} ${y}`
}
