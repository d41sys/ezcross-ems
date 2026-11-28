/**
 * Shared assets for the Effects family (components/ui/*-fx.tsx).
 * Keyframes live in app/globals.css under "Effects".
 */

const noise = (saturate: boolean) =>
  `url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='220' height='220'%3E%3Cfilter id='n'%3E%3CfeTurbulence type='fractalNoise' baseFrequency='0.85' numOctaves='3' stitchTiles='stitch'/%3E${
    saturate ? '' : "%3CfeColorMatrix type='saturate' values='0'/%3E"
  }%3C/filter%3E%3Crect width='100%25' height='100%25' filter='url(%23n)'/%3E%3C/svg%3E")`

/** Monochrome fractal noise tile (220px). */
export const GRAIN_URL = noise(false)
/** Coloured fractal noise tile (220px). */
export const GRAIN_URL_COLOR = noise(true)

export type FxSpeed = 'slow' | 'medium' | 'fast'

/** Accent pair used by RGB-split effects: warm (red channel) and cool (blue channel). */
export const FX_CHANNEL_A = 'color-mix(in oklab, var(--danger-solid) 75%, transparent)'
export const FX_CHANNEL_B = 'color-mix(in oklab, var(--info-solid) 75%, transparent)'
