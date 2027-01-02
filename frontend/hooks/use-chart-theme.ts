'use client'

import { useEffect, useState } from 'react'

/**
 * ECharts draws on canvas, so it cannot evaluate `var()` or `color-mix()`.
 * The chart palette therefore resolves the DS tokens to concrete `rgb()`/`rgba()`
 * strings from the live document and re-resolves whenever the theme class (or
 * surface style) on `<html>` changes, so dark and light both follow the tokens.
 */

const BASE_TOKENS = {
  /** Primary text (titles, emphasised values). */
  textColor: '--text-default',
  /** Secondary text. */
  softColor: '--text-soft',
  /** Axis labels, legends, meta text. */
  axisColor: '--text-muted',
  /** Split lines and grid rules. */
  gridColor: '--border-subtle',
  /** Axis lines and item outlines. */
  borderColor: '--border-default',
  tooltipBg: '--surface-bg',
  tooltipBorder: '--border-default',
  tooltipText: '--text-default',
  surface: '--surface-bg',
  canvas: '--surface-canvas',
  subtle: '--surface-subtle',
  /** Brand accent for highlighted series / markers. */
  accent: '--interactive-primary-bg',
  /** Brand accent tuned for text/strokes on the current surface. */
  accentText: '--accent-text',
  success: '--success-solid',
  warning: '--warning-solid',
  danger: '--danger-solid',
  info: '--info-solid',
} as const

const NODE_TOKENS = {
  pv: '--node-pv',
  bess: '--node-bess',
  heatPump: '--node-heat-pump',
  boiler: '--node-boiler',
  grid: '--node-grid',
  elecDemand: '--node-elec-demand',
  heatDemand: '--node-heat-demand',
} as const

/** The lines of an energy balance, the same in every chart. */
const FLOW_TOKENS = {
  pv: '--series-pv',
  load: '--series-load',
  grid: '--series-grid',
  battery: '--series-battery',
  soc: '--series-soc',
} as const

const STATUS_TOKENS = {
  blue: '--status-blue',
  indigo: '--status-indigo',
  violet: '--status-violet',
  magenta: '--status-magenta',
  pink: '--status-pink',
  red: '--status-red',
  orange: '--status-orange',
  yellow: '--status-yellow',
  moss: '--status-moss',
  green: '--status-green',
  emerald: '--status-emerald',
  aqua: '--status-aqua',
  cyan: '--status-cyan',
  gray: '--status-gray',
} as const

/** Secondary categorical series order after DESIGN.md primary green (`theme.accent`). */
const SERIES_ORDER = ['blue', 'yellow', 'red', 'emerald', 'cyan'] as const satisfies readonly ChartStatusKey[]

type BaseKey = keyof typeof BASE_TOKENS
type ChartNodeKey = keyof typeof NODE_TOKENS
type ChartFlowKey = keyof typeof FLOW_TOKENS
export type ChartStatusKey = keyof typeof STATUS_TOKENS

export type ChartTheme = Record<BaseKey, string> & {
  isDark: boolean
  node: Record<ChartNodeKey, string>
  flow: Record<ChartFlowKey, string>
  status: Record<ChartStatusKey, string>
  /** Categorical series colours, resolved from `--status-*`. */
  series: readonly string[]
  /** Mono font stack for axis numbers and tooltip values (BU grammar). */
  monoFont: string
}

/** Server / non-browser fallback (light theme values from globals.css). */
const FALLBACK_BASE: Record<BaseKey, string> = {
  textColor: 'rgb(20, 20, 22)',
  softColor: 'rgb(85, 85, 93)',
  axisColor: 'rgb(115, 115, 124)',
  gridColor: 'rgb(239, 239, 242)',
  borderColor: 'rgb(230, 230, 234)',
  tooltipBg: 'rgb(255, 255, 255)',
  tooltipBorder: 'rgb(230, 230, 234)',
  tooltipText: 'rgb(20, 20, 22)',
  surface: 'rgb(255, 255, 255)',
  canvas: 'rgb(247, 247, 248)',
  subtle: 'rgb(243, 243, 245)',
  accent: 'rgb(13, 122, 66)',
  accentText: 'rgb(11, 107, 58)',
  success: 'rgb(22, 163, 74)',
  warning: 'rgb(217, 119, 6)',
  danger: 'rgb(239, 68, 68)',
  info: 'rgb(37, 99, 235)',
}

const FALLBACK_NODE: Record<ChartNodeKey, string> = {
  pv: 'rgb(245, 158, 11)',
  bess: 'rgb(37, 99, 235)',
  heatPump: 'rgb(220, 38, 38)',
  boiler: 'rgb(234, 88, 12)',
  grid: 'rgb(107, 114, 128)',
  elecDemand: 'rgb(22, 163, 74)',
  heatDemand: 'rgb(220, 38, 38)',
}

const FALLBACK_FLOW: Record<ChartFlowKey, string> = {
  pv: 'rgb(224, 169, 18)',
  load: 'rgb(225, 87, 89)',
  grid: 'rgb(78, 121, 167)',
  battery: 'rgb(89, 161, 79)',
  soc: 'rgb(176, 122, 161)',
}

const FALLBACK_STATUS: Record<ChartStatusKey, string> = {
  blue: 'rgb(59, 130, 246)',
  indigo: 'rgb(99, 102, 241)',
  violet: 'rgb(139, 92, 246)',
  magenta: 'rgb(217, 70, 239)',
  pink: 'rgb(236, 72, 153)',
  red: 'rgb(239, 68, 68)',
  orange: 'rgb(249, 115, 22)',
  yellow: 'rgb(251, 191, 36)',
  moss: 'rgb(101, 163, 13)',
  green: 'rgb(16, 185, 129)',
  emerald: 'rgb(52, 211, 153)',
  aqua: 'rgb(20, 184, 166)',
  cyan: 'rgb(6, 182, 212)',
  gray: 'rgb(156, 163, 175)',
}

const FALLBACK_MONO = 'ui-monospace, monospace'

function withSeries(theme: Omit<ChartTheme, 'series'>): ChartTheme {
  return { ...theme, series: [theme.accent, ...SERIES_ORDER.map((key) => theme.status[key])] }
}

const FALLBACK: ChartTheme = Object.freeze({
  ...FALLBACK_BASE,
  isDark: false,
  node: Object.freeze({ ...FALLBACK_NODE }),
  flow: Object.freeze({ ...FALLBACK_FLOW }),
  status: Object.freeze({ ...FALLBACK_STATUS }),
  series: Object.freeze([FALLBACK_BASE.accent, ...SERIES_ORDER.map((key) => FALLBACK_STATUS[key])]),
  monoFont: FALLBACK_MONO,
})

/* ── Colour maths (canvas-safe rgb/rgba strings) ─────────────────────────── */

type Rgba = [r: number, g: number, b: number, a: number]

const clamp = (v: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, v))

function parseChannel(raw: string, scale: number): number {
  return raw.endsWith('%') ? (parseFloat(raw) / 100) * scale : parseFloat(raw)
}

/** Parse hex, `rgb()`/`rgba()` (comma or space syntax) and `color(srgb …)` into RGBA. */
function parseColor(input: string | undefined): Rgba | null {
  if (!input) return null
  const value = input.trim().toLowerCase()
  if (value.startsWith('#')) {
    const hex = value.slice(1)
    if (!/^[0-9a-f]+$/.test(hex) || ![3, 4, 6, 8].includes(hex.length)) return null
    const full = hex.length <= 4 ? [...hex].map((c) => c + c).join('') : hex
    const n = (i: number) => parseInt(full.slice(i, i + 2), 16)
    return [n(0), n(2), n(4), full.length === 8 ? n(6) / 255 : 1]
  }
  const fn = /^(rgba?|color)\((.*)\)$/.exec(value)
  if (!fn) return null
  const [channelsPart, alphaPart] = fn[2].split('/')
  let parts = channelsPart.trim().split(/[\s,]+/).filter(Boolean)
  const trimmedAlpha = alphaPart?.trim()
  if (fn[1] === 'color') {
    if (parts[0] !== 'srgb') return null
    parts = parts.slice(1)
    if (parts.length < 3) return null
    const [r, g, b] = parts.slice(0, 3).map((p) => parseChannel(p, 1) * 255)
    const a = trimmedAlpha ? parseChannel(trimmedAlpha, 1) : 1
    return [r, g, b, a].some((v) => !Number.isFinite(v)) ? null : [r, g, b, a]
  }
  if (parts.length < 3) return null
  const [r, g, b] = parts.slice(0, 3).map((p) => parseChannel(p, 255))
  const a = trimmedAlpha
    ? parseChannel(trimmedAlpha, 1)
    : parts[3] !== undefined
      ? parseChannel(parts[3], 1)
      : 1
  return [r, g, b, a].some((v) => !Number.isFinite(v)) ? null : [r, g, b, a]
}

function formatColor([r, g, b, a]: Rgba): string {
  const c = (v: number) => Math.round(clamp(v, 0, 255))
  const alpha = Math.round(clamp(a, 0, 1) * 1000) / 1000
  return alpha >= 1 ? `rgb(${c(r)}, ${c(g)}, ${c(b)})` : `rgba(${c(r)}, ${c(g)}, ${c(b)}, ${alpha})`
}

/** `color` with its opacity multiplied by `alpha` (e.g. area fills, translucent bars). */
export function withAlpha(color: string, alpha: number): string {
  if (!Number.isFinite(alpha)) return color
  const rgba = parseColor(color)
  if (!rgba) return color
  return formatColor([rgba[0], rgba[1], rgba[2], rgba[3] * alpha])
}

/** Linear sRGB blend, equivalent to `color-mix(in srgb, a, b <amount>)`. */
function mixColors(a: string, b: string, amount: number): string {
  const safeAmount = Number.isFinite(amount) ? amount : 0.5
  const from = parseColor(a)
  const to = parseColor(b)
  if (!from || !to) return safeAmount < 0.5 ? a : b
  const t = clamp(safeAmount, 0, 1)
  return formatColor(from.map((v, i) => v + (to[i] - v) * t) as Rgba)
}

/** `steps` evenly spaced colours from `from` to `to` (inclusive). */
export function colorRamp(from: string, to: string, steps: number): string[] {
  if (!Number.isFinite(steps)) return [to]
  const count = Math.floor(steps)
  if (count <= 1) return [to]
  return Array.from({ length: count }, (_, i) => mixColors(from, to, i / (count - 1)))
}

/** Low → high ramp for sequential heatmaps: `--surface-subtle` (composited on the surface) to `--interactive-primary-bg`. */
export function sequentialRamp(theme: ChartTheme, steps = 5): string[] {
  const subtle = parseColor(theme.subtle)
  const low = subtle
    ? mixColors(theme.surface, formatColor([subtle[0], subtle[1], subtle[2], 1]), subtle[3])
    : theme.subtle
  return colorRamp(low, theme.accent, steps)
}

/* ── Token resolution ─────────────────────────────────────────────────────── */

const BASE_KEYS = Object.keys(BASE_TOKENS) as BaseKey[]
const NODE_KEYS = Object.keys(NODE_TOKENS) as ChartNodeKey[]
const FLOW_KEYS = Object.keys(FLOW_TOKENS) as ChartFlowKey[]
const STATUS_KEYS = Object.keys(STATUS_TOKENS) as ChartStatusKey[]

function areChartThemesEqual(a: ChartTheme, b: ChartTheme): boolean {
  if (a === b) return true
  if (a.isDark !== b.isDark || a.monoFont !== b.monoFont) return false
  if (a.series.length !== b.series.length) return false
  for (let i = 0; i < a.series.length; i += 1) {
    if (a.series[i] !== b.series[i]) return false
  }
  for (const key of BASE_KEYS) {
    if (a[key] !== b[key]) return false
  }
  for (const key of NODE_KEYS) {
    if (a.node[key] !== b.node[key]) return false
  }
  for (const key of FLOW_KEYS) {
    if (a.flow[key] !== b.flow[key]) return false
  }
  for (const key of STATUS_KEYS) {
    if (a.status[key] !== b.status[key]) return false
  }
  return true
}

function getStyleResolver(): ((elt: Element) => CSSStyleDeclaration) | null {
  if (typeof window !== 'undefined' && typeof window.getComputedStyle === 'function') {
    return window.getComputedStyle.bind(window)
  }
  if (typeof globalThis.getComputedStyle === 'function') {
    return globalThis.getComputedStyle.bind(globalThis)
  }
  return null
}

/** Resolve DS tokens (including `var()`/`color-mix()` chains) to canvas-safe colours. */
export function resolveChartTheme(): ChartTheme {
  if (typeof document === 'undefined' || !document.documentElement) return FALLBACK

  const computeStyle = getStyleResolver()
  if (!computeStyle) return FALLBACK

  const root = document.documentElement
  const isDark = Boolean(root.classList?.contains?.('dark'))

  let rootStyle: CSSStyleDeclaration | null = null
  try {
    rootStyle = computeStyle(root)
  } catch {
    return FALLBACK
  }
  if (!rootStyle || typeof rootStyle.getPropertyValue !== 'function') return FALLBACK

  let probe: HTMLSpanElement | null = null
  try {
    if (typeof document.createElement === 'function' && typeof root.appendChild === 'function') {
      try {
        const el = document.createElement('span')
        el.style.display = 'none'
        root.appendChild(el)
        probe = el
      } catch {
        probe = null
      }
    }

    const resolve = (token: string, fallback: string): string => {
      const declared = (rootStyle.getPropertyValue(token) ?? '').trim()
      if (!declared) return fallback

      const direct = parseColor(declared)
      if (direct) return formatColor(direct)

      if (
        !declared.includes('var(') &&
        typeof CSS !== 'undefined' &&
        typeof CSS.supports === 'function' &&
        !CSS.supports('color', declared)
      ) {
        return fallback
      }

      if (probe) {
        try {
          probe.style.color = ''
          probe.style.color = `var(${token})`
          const computed = parseColor(computeStyle(probe)?.color)
          if (computed) return formatColor(computed)
        } catch {
          // Fall back cleanly if the engine cannot compute the probe style.
        }
      }

      return fallback
    }

    const resolveAll = <K extends string>(tokens: Record<K, string>, fallback: Record<K, string>) =>
      Object.fromEntries(
        (Object.keys(tokens) as K[]).map((key) => [key, resolve(tokens[key], fallback[key])]),
      ) as Record<K, string>

    const base = resolveAll(BASE_TOKENS, FALLBACK_BASE)
    const node = resolveAll(NODE_TOKENS, FALLBACK_NODE)
    const flow = resolveAll(FLOW_TOKENS, FALLBACK_FLOW)
    const status = resolveAll(STATUS_TOKENS, FALLBACK_STATUS)

    const monoFont =
      (rootStyle.getPropertyValue('--font-figures') ?? '').trim() ||
      (rootStyle.getPropertyValue('--font-mono') ?? '').trim() ||
      FALLBACK_MONO

    return withSeries({ ...base, isDark, node, flow, status, monoFont })
  } finally {
    probe?.remove?.()
  }
}

/**
 * Token-driven chart palette. Resolves synchronously on the client (charts only
 * paint after mount) and follows theme/surface-style changes on `<html>`.
 */
export function useChartTheme(): ChartTheme {
  const [theme, setTheme] = useState<ChartTheme>(() => resolveChartTheme())

  useEffect(() => {
    if (typeof document === 'undefined' || !document.documentElement) return

    let active = true
    const refresh = () => {
      if (!active) return
      const next = resolveChartTheme()
      setTheme((prev) => (areChartThemesEqual(prev, next) ? prev : next))
    }
    refresh()

    let observer: MutationObserver | null = null
    if (typeof MutationObserver !== 'undefined') {
      // next-themes and Storybook toggle the class on <html>; follow it.
      observer = new MutationObserver(refresh)
      observer.observe(document.documentElement, {
        attributes: true,
        attributeFilter: ['class', 'data-surface-style'],
      })
    }

    let mediaQuery: MediaQueryList | null = null
    if (typeof window !== 'undefined' && typeof window.matchMedia === 'function') {
      try {
        mediaQuery = window.matchMedia('(prefers-color-scheme: dark)')
        if (mediaQuery) {
          if (typeof mediaQuery.addEventListener === 'function') {
            mediaQuery.addEventListener('change', refresh)
          } else if (typeof mediaQuery.addListener === 'function') {
            mediaQuery.addListener(refresh)
          }
        }
      } catch {
        mediaQuery = null
      }
    }

    return () => {
      active = false
      observer?.disconnect()
      if (mediaQuery) {
        if (typeof mediaQuery.removeEventListener === 'function') {
          mediaQuery.removeEventListener('change', refresh)
        } else if (typeof mediaQuery.removeListener === 'function') {
          mediaQuery.removeListener(refresh)
        }
      }
    }
  }, [])

  return theme
}
