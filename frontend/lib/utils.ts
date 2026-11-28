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

/**
 * Format a number as a power value with unit.
 * Values >= 1000 kW are converted to MW.
 */
export function formatPower(kw: number): string {
  if (Math.abs(kw) >= 1000) {
    return `${(kw / 1000).toFixed(1)} MW`
  }
  return `${kw.toFixed(1)} kW`
}

/**
 * Format a number as an energy value with unit.
 * Values >= 1000 kWh are converted to MWh.
 */
export function formatEnergy(kwh: number): string {
  if (Math.abs(kwh) >= 1000) {
    return `${(kwh / 1000).toFixed(1)} MWh`
  }
  return `${kwh.toFixed(1)} kWh`
}

/**
 * Format floor area in m².
 */
export function formatArea(m2: number): string {
  return `${Math.round(m2).toLocaleString()} m²`
}

/**
 * Format a byte count into a human-readable file size string.
 * Handles null by returning an em-dash placeholder.
 */
export function formatBytes(bytes: number | null): string {
  if (bytes === null) return '—'
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
}
