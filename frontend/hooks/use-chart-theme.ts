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

/** Categorical series order (semantic for existing charts: PV, base load, exchange, battery, SoC, extra). */
const SERIES_ORDER = ['indigo', 'emerald', 'yellow', 'cyan', 'violet', 'pink'] as const satisfies readonly ChartStatusKey[]

type BaseKey = keyof typeof BASE_TOKENS
type ChartNodeKey = keyof typeof NODE_TOKENS
export type ChartStatusKey = keyof typeof STATUS_TOKENS

export type ChartTheme = Record<BaseKey, string> & {
  isDark: boolean
  node: Record<ChartNodeKey, string>
  status: Record<ChartStatusKey, string>
  /** Categorical series colours, resolved from `--status-*`. */
  series: readonly string[]
  /** Mono font stack for axis numbers and tooltip values (BU grammar). */
  monoFont: string
}

/** Server / non-browser fallback (light theme values from globals.css). */
const FALLBACK_BASE: Record<BaseKey, string> = {
  textColor: 'rgb(15, 23, 42)',
  softColor: 'rgb(75, 85, 99)',
  axisColor: 'rgb(107, 114, 128)',
  gridColor: 'rgba(0, 0, 0, 0.06)',
  borderColor: 'rgba(0, 0, 0, 0.1)',
  tooltipBg: 'rgb(255, 255, 255)',
  tooltipBorder: 'rgba(0, 0, 0, 0.1)',
  tooltipText: 'rgb(15, 23, 42)',
  surface: 'rgb(255, 255, 255)',
  canvas: 'rgb(247, 247, 245)',
  subtle: 'rgb(243, 244, 246)',
  accent: 'rgb(11, 110, 59)',
  accentText: 'rgb(11, 110, 59)',
  success: 'rgb(16, 185, 129)',
  warning: 'rgb(245, 158, 11)',
  danger: 'rgb(220, 38, 38)',
  info: 'rgb(14, 165, 233)',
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
  return { ...theme, series: SERIES_ORDER.map((key) => theme.status[key]) }
}

const FALLBACK: ChartTheme = withSeries({
  ...FALLBACK_BASE,
  isDark: false,
  node: FALLBACK_NODE,
  status: FALLBACK_STATUS,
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
  if (fn[1] === 'color') {
    if (parts[0] !== 'srgb') return null
    parts = parts.slice(1)
    if (parts.length < 3) return null
    const [r, g, b] = parts.map((p) => parseChannel(p, 1) * 255)
    const a = alphaPart ? parseChannel(alphaPart.trim(), 1) : 1
    return [r, g, b, a]
  }
  if (parts.length < 3) return null
  const [r, g, b] = parts.slice(0, 3).map((p) => parseChannel(p, 255))
  const a = alphaPart ? parseChannel(alphaPart.trim(), 1) : parts[3] ? parseChannel(parts[3], 1) : 1
  return [r, g, b, a].some(Number.isNaN) ? null : [r, g, b, a]
}

function formatColor([r, g, b, a]: Rgba): string {
  const c = (v: number) => Math.round(clamp(v, 0, 255))
  const alpha = Math.round(clamp(a, 0, 1) * 1000) / 1000
  return alpha >= 1 ? `rgb(${c(r)}, ${c(g)}, ${c(b)})` : `rgba(${c(r)}, ${c(g)}, ${c(b)}, ${alpha})`
}

/** `color` with its opacity multiplied by `alpha` (e.g. area fills, translucent bars). */
export function withAlpha(color: string, alpha: number): string {
  const rgba = parseColor(color)
  if (!rgba) return color
  return formatColor([rgba[0], rgba[1], rgba[2], rgba[3] * alpha])
}

/** Linear sRGB blend, equivalent to `color-mix(in srgb, a, b <amount>)`. */
function mixColors(a: string, b: string, amount: number): string {
  const from = parseColor(a)
  const to = parseColor(b)
  if (!from || !to) return amount < 0.5 ? a : b
  const t = clamp(amount, 0, 1)
  return formatColor(from.map((v, i) => v + (to[i] - v) * t) as Rgba)
}

/** `steps` evenly spaced colours from `from` to `to` (inclusive). */
export function colorRamp(from: string, to: string, steps: number): string[] {
  if (steps <= 1) return [to]
  return Array.from({ length: steps }, (_, i) => mixColors(from, to, i / (steps - 1)))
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

/** Resolve DS tokens (including `var()`/`color-mix()` chains) to canvas-safe colours. */
export function resolveChartTheme(): ChartTheme {
  if (typeof document === 'undefined') return FALLBACK
  const root = document.documentElement
  const isDark = root.classList.contains('dark')
  const rootStyle = getComputedStyle(root)
  const probe = document.createElement('span')
  probe.style.display = 'none'
  root.appendChild(probe)

  const resolve = (token: string, fallback: string): string => {
    probe.style.color = ''
    probe.style.color = `var(${token})`
    const computed = parseColor(getComputedStyle(probe).color)
    if (computed) return formatColor(computed)
    // Engines that cannot compute the probe still expose the raw declared value.
    const raw = parseColor(rootStyle.getPropertyValue(token))
    return raw ? formatColor(raw) : fallback
  }
  const resolveAll = <K extends string>(tokens: Record<K, string>, fallback: Record<K, string>) =>
    Object.fromEntries(
      (Object.keys(tokens) as K[]).map((key) => [key, resolve(tokens[key], fallback[key])]),
    ) as Record<K, string>

  const base = resolveAll(BASE_TOKENS, FALLBACK_BASE)
  const node = resolveAll(NODE_TOKENS, FALLBACK_NODE)
  const status = resolveAll(STATUS_TOKENS, FALLBACK_STATUS)
  probe.remove()

  const monoFont =
    rootStyle.getPropertyValue('--font-figures').trim() || rootStyle.getPropertyValue('--font-mono').trim() || FALLBACK_MONO
  return withSeries({ ...base, isDark, node, status, monoFont })
}

/**
 * Token-driven chart palette. Resolves synchronously on the client (charts only
 * paint after mount) and follows theme/surface-style changes on `<html>`.
 */
export function useChartTheme(): ChartTheme {
  const [theme, setTheme] = useState<ChartTheme>(() => resolveChartTheme())

  useEffect(() => {
    const refresh = () => {
      const next = resolveChartTheme()
      setTheme((prev) => (JSON.stringify(prev) === JSON.stringify(next) ? prev : next))
    }
    refresh()
    // next-themes and Storybook toggle the class on <html>; follow it.
    const observer = new MutationObserver(refresh)
    observer.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ['class', 'data-surface-style'],
    })
    return () => observer.disconnect()
  }, [])

  return theme
}
