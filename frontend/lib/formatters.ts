/**
 * Pure formatting utilities for DigiRES.
 * No React dependencies.
 */

export type DateFormatStyle = 'short' | 'medium' | 'long'

function normalizeZero(v: number): number {
  return v === 0 ? 0 : v
}

function sanitizeDigits(digits: number | undefined): number | undefined {
  if (digits === undefined || !Number.isFinite(digits)) return undefined
  return Math.min(20, Math.max(0, Math.trunc(digits)))
}

function toDate(d: Date | string | number): Date | null {
  if (d instanceof Date) return Number.isFinite(d.getTime()) ? d : null
  if (typeof d === 'number') {
    if (!Number.isFinite(d)) return null
    const parsed = new Date(d)
    return Number.isFinite(parsed.getTime()) ? parsed : null
  }
  if (typeof d === 'string') {
    if (d.trim() === '') return null
    const parsed = new Date(d)
    return Number.isFinite(parsed.getTime()) ? parsed : null
  }
  return null
}

/** Browser time zone, falling back to UTC. */
export function browserTimeZone(): string {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC'
  } catch {
    return 'UTC'
  }
}

/**
 * Format a date in en-GB locale (day month year).
 */
export function formatDate(
  d: Date | string | number | null | undefined,
  style: DateFormatStyle = 'medium',
): string {
  if (d == null) return '—'
  const date = toDate(d)
  if (!date) return '—'

  switch (style) {
    case 'short':
      // e.g. 26/09/2026
      return date.toLocaleDateString('en-GB', {
        day: '2-digit',
        month: '2-digit',
        year: 'numeric',
      })
    case 'long':
      // e.g. 26 September 2026
      return date.toLocaleDateString('en-GB', {
        day: 'numeric',
        month: 'long',
        year: 'numeric',
      })
    case 'medium':
    default:
      // e.g. 26 Sep 2026
      return date.toLocaleDateString('en-GB', {
        day: 'numeric',
        month: 'short',
        year: 'numeric',
      })
  }
}

/**
 * Format a date and time in en-GB locale.
 */
export function formatDateTime(
  d: Date | string | number | null | undefined,
  style: DateFormatStyle = 'medium',
): string {
  if (d == null) return '—'
  const date = toDate(d)
  if (!date) return '—'

  return `${formatDate(date, style)}, ${formatTime(date, style === 'long')}`
}

/**
 * Format a time of day in en-GB locale, 24h (e.g. "14:05", or "14:05:09" with seconds).
 */
export function formatTime(d: Date | string | number | null | undefined, withSeconds = false): string {
  if (d == null) return '—'
  const date = toDate(d)
  if (!date) return '—'
  return date.toLocaleTimeString('en-GB', {
    hour: '2-digit',
    minute: '2-digit',
    second: withSeconds ? '2-digit' : undefined,
    hour12: false,
  })
}

/**
 * Format relative time (e.g. "Just now", "5m ago", "2h ago", "3d ago", "2mo ago", "1y ago").
 */
export function formatRelativeTime(
  d: Date | string | number | null | undefined,
  now: Date | number = new Date(),
): string {
  if (d == null) return '—'
  const date = toDate(d)
  if (!date) return '—'

  const nowMs = now instanceof Date ? now.getTime() : typeof now === 'number' ? now : NaN
  if (!Number.isFinite(nowMs)) return '—'

  const diffMs = nowMs - date.getTime()
  if (!Number.isFinite(diffMs)) return '—'

  // Future or less than 10 seconds ago
  if (diffMs < 10_000) return 'Just now'

  const diffSec = Math.floor(diffMs / 1000)
  if (diffSec < 60) return `${diffSec}s ago`

  const diffMin = Math.floor(diffSec / 60)
  if (diffMin < 60) return `${diffMin}m ago`

  const diffHours = Math.floor(diffMin / 60)
  if (diffHours < 24) return `${diffHours}h ago`

  const diffDays = Math.floor(diffHours / 24)
  if (diffDays < 30) return `${diffDays}d ago`

  const diffMonths = Math.floor(diffDays / 30)
  if (diffMonths < 12) return `${diffMonths}mo ago`

  const diffYears = Math.floor(diffDays / 365)
  return `${diffYears}y ago`
}

/**
 * Format a duration in seconds (e.g. "42s", "1h 05m", "3m 12s").
 */
export function formatDuration(seconds: number | null | undefined): string {
  if (seconds == null || !Number.isFinite(seconds)) return '—'
  if (seconds <= 0) return '0s'
  // Sub-second work (tool calls, short reasoning) would otherwise round to "0s".
  if (seconds < 0.9995) return `${Math.max(1, Math.round(seconds * 1000))} ms`

  const s = Math.round(seconds)
  if (s < 60) return `${s}s`

  const m = Math.floor(s / 60)
  const remSec = s % 60

  if (m < 60) {
    return remSec > 0 ? `${m}m ${remSec}s` : `${m}m`
  }

  const h = Math.floor(m / 60)
  const remMin = m % 60
  return `${h}h ${String(remMin).padStart(2, '0')}m`
}

/**
 * Format general number with optional digits and locale grouping.
 */
export function formatNumber(
  v: number | null | undefined,
  digits?: number,
): string {
  if (v == null || !Number.isFinite(v)) return '—'
  const safeDigits = sanitizeDigits(digits)
  let normalized = normalizeZero(v)
  if (safeDigits !== undefined) {
    if (normalized < 0 && Number(normalized.toFixed(safeDigits)) === 0) {
      normalized = 0
    }
    return normalized.toLocaleString('en-GB', {
      minimumFractionDigits: safeDigits,
      maximumFractionDigits: safeDigits,
    })
  }
  if (normalized < 0 && Number(normalized.toFixed(3)) === 0) {
    normalized = 0
  }
  return normalized.toLocaleString('en-GB')
}

/**
 * Format power value given in kW with automatic scaling to W, kW, or MW.
 */
export function formatPower(kw: number | null | undefined): string {
  if (kw == null || !Number.isFinite(kw)) return '—'
  const normalized = normalizeZero(kw)
  const abs = Math.abs(normalized)

  if (abs === 0) return '0 kW'

  if (abs < 1 && Math.round(abs * 1000) < 1000) {
    const w = normalizeZero(Math.round(normalized * 1000))
    return `${formatNumber(w)} W`
  }

  if (abs >= 1000) {
    const mw = normalized / 1000
    const digits = Math.abs(mw) >= 10 ? 1 : 2
    return `${formatNumber(mw, digits)} MW`
  }

  const digits = abs >= 100 ? 0 : 1
  return `${formatNumber(normalized, digits)} kW`
}

/**
 * Format energy value given in kWh with automatic scaling to kWh, MWh, or GWh.
 */
export function formatEnergy(kwh: number | null | undefined): string {
  if (kwh == null || !Number.isFinite(kwh)) return '—'
  const normalized = normalizeZero(kwh)
  const abs = Math.abs(normalized)

  if (abs === 0) return '0 kWh'

  if (abs >= 1_000_000) {
    const gwh = normalized / 1_000_000
    const digits = Math.abs(gwh) >= 10 ? 1 : 2
    return `${formatNumber(gwh, digits)} GWh`
  }

  if (abs >= 1_000) {
    const mwh = normalized / 1_000
    const digits = Math.abs(mwh) >= 10 ? 1 : 2
    return `${formatNumber(mwh, digits)} MWh`
  }

  const digits = abs >= 100 ? 0 : 1
  return `${formatNumber(normalized, digits)} kWh`
}

/**
 * Format a percentage value (e.g. formatPercent(42) => "42%").
 */
export function formatPercent(
  v: number | null | undefined,
  digits: number = 0,
): string {
  if (v == null || !Number.isFinite(v)) return '—'
  const safeDigits = sanitizeDigits(digits) ?? 0
  return `${formatNumber(normalizeZero(v), safeDigits)}%`
}

/**
 * Format currency in EUR (default) or other currency code.
 */
export function formatCurrency(
  v: number | null | undefined,
  currency: string = 'EUR',
): string {
  if (v == null || !Number.isFinite(v)) return '—'
  let normalized = normalizeZero(v)
  if (normalized < 0 && Number(normalized.toFixed(2)) === 0) {
    normalized = 0
  }
  try {
    return new Intl.NumberFormat('en-GB', {
      style: 'currency',
      currency,
      minimumFractionDigits: 2,
      maximumFractionDigits: 2,
    }).format(normalized)
  } catch {
    return `${formatNumber(normalized, 2)} ${currency}`
  }
}
