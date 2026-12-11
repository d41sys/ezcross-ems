import { type ClassValue, clsx } from 'clsx'
import { extendTailwindMerge } from 'tailwind-merge'

/* tailwind-merge only knows Tailwind's default scale, so it files our @theme
 * font sizes and the mono utilities under text *colour* and drops them when a
 * text colour follows (e.g. `text-eyebrow text-(--text-muted)`). Register them:
 * sizes and the eyebrow roles conflict with text-xs/sm/…; `text-numeric`
 * (mono + tabular-nums) conflicts with nothing. */
const twMerge = extendTailwindMerge<'numeric'>({
  extend: {
    classGroups: {
      'font-size': [
        {
          text: [
            '2xs',
            'eyebrow',
            'eyebrow-sm',
            'chrome',
            'meta',
            'row',
            'section',
            'page-title',
            'page-sub',
            'table-header',
            'table-cell',
            'dropdown-item',
            'tooltip',
            'panel-label',
            'panel-control',
            'panel-title',
          ],
        },
      ],
      numeric: ['text-numeric'],
    },
  },
})

/** Merge Tailwind classes safely (shadcn/ui compatible) */
export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs))
}

function formatFixedOne(value: number): string {
  const rounded = Number(value.toFixed(1))
  return (rounded === 0 ? 0 : rounded).toFixed(1)
}

/**
 * Format a number as a power value with unit.
 * Values >= 1000 kW are converted to MW.
 * Non-finite, null, or undefined inputs return an em-dash placeholder.
 */
export function formatPower(kw: number | null | undefined): string {
  if (typeof kw !== 'number' || !Number.isFinite(kw)) return '—'
  if (Math.abs(kw) >= 1000) {
    return `${formatFixedOne(kw / 1000)} MW`
  }
  return `${formatFixedOne(kw)} kW`
}

/**
 * Format a number as an energy value with unit.
 * Values >= 1000 kWh are converted to MWh.
 * Non-finite, null, or undefined inputs return an em-dash placeholder.
 */
export function formatEnergy(kwh: number | null | undefined): string {
  if (typeof kwh !== 'number' || !Number.isFinite(kwh)) return '—'
  if (Math.abs(kwh) >= 1000) {
    return `${formatFixedOne(kwh / 1000)} MWh`
  }
  return `${formatFixedOne(kwh)} kWh`
}

/**
 * Format floor area in m².
 * Non-finite, negative, null, or undefined inputs return an em-dash placeholder.
 */
export function formatArea(m2: number | null | undefined): string {
  if (typeof m2 !== 'number' || !Number.isFinite(m2) || m2 < 0) return '—'
  const rounded = Math.round(m2)
  const safe = rounded === 0 ? 0 : rounded
  return `${safe.toLocaleString('en-GB')} m²`
}

/**
 * Format a byte count into a human-readable file size string.
 * Handles null, undefined, negative, and non-finite inputs by returning an em-dash placeholder.
 */
export function formatBytes(bytes: number | null | undefined): string {
  if (typeof bytes !== 'number' || !Number.isFinite(bytes) || bytes < 0) return '—'
  const safe = bytes === 0 ? 0 : bytes
  const roundedBytes = Math.round(safe)
  if (roundedBytes < 1024) return `${roundedBytes} B`
  if (safe < 1024 * 1024) return `${formatFixedOne(safe / 1024)} KB`
  if (safe < 1024 * 1024 * 1024) return `${formatFixedOne(safe / (1024 * 1024))} MB`
  return `${formatFixedOne(safe / (1024 * 1024 * 1024))} GB`
}
