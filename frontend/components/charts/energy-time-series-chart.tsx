'use client'

import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import type { EChartsOption, ECharts, SeriesOption } from 'echarts'
import { ChevronLeft, ChevronRight } from '@/components/ui/solar-icons'

import { Button, DatePicker, Popover, PopoverContent, PopoverTrigger, ToggleGroup } from '@/components/ui'
import { AnimatedNumber } from '@/components/motion'
import { EChartsBase } from '@/components/charts/echarts-base'
import { useEnergyTimeSeriesLink, type ChartCursor, type EnergyTimeSeriesView, type KeyedZoom } from './energy-time-series-link'
import { readDataZoomWindow } from '@/lib/visualization-utils'
import { buildVisualizationChartOption } from '@/lib/visualization-chart-options'
import { formatEnergy } from '@/lib/formatters'
import { useChartTheme } from '@/hooks/use-chart-theme'
import { cn } from '@/lib/utils'

export interface EnergyTimeSeriesSeries {
  id: string
  label: string
  /** Shown in the legend and above the axis, e.g. 'kW', 'kWh', '%', 'EUR/kWh'. */
  unit: string
  /** 'power' plots on the left axis, 'state' on the right one (SoC, prices, …). */
  axis: 'power' | 'state'
  values: number[]
  color: string
  fillOpacity?: number
  dashed?: boolean
  step?: 'start' | 'end' | 'middle'
  /**
   * `bar`: one bar per sample from the zero line (e.g. a forecast error), drawn on the same axis as
   * the lines; `fillOpacity` is the bar opacity. Defaults to `line`.
   */
  kind?: 'line' | 'bar'
  /** Bar colour for negative values (`kind: 'bar'`); defaults to `color`. */
  negativeColor?: string
  /**
   * Interval band: when set, the series is a shaded area between `lower` and `values` (the upper
   * bound) instead of a line — e.g. a P10–P90 forecast interval. `fillOpacity` is the band opacity.
   */
  lower?: number[]
  /**
   * Power series only: while nothing is hovered, the legend shows the energy over the shown day or year
   * ("0 kWh" when there was none) instead of a dash. Needs `samplesPerDay`.
   */
  energyTotal?: boolean
}

/** Horizontal reference line (e.g. SoC limits) drawn across the plot on one axis. */
export interface EnergyTimeSeriesReferenceLine {
  axis: 'power' | 'state'
  value: number
  label: string
}

/** A shaded span of samples (inclusive indices into `labels`), e.g. the training or test window. */
export interface EnergyTimeSeriesHighlight {
  from: number
  to: number
  label: string
  color: string
  /** Fill opacity of the span (default 0.08). */
  opacity?: number
  /** Where the label sits; a narrow span at the right edge reads better right-aligned. */
  labelPosition?: 'insideTop' | 'insideTopLeft' | 'insideTopRight'
}

interface EnergyTimeSeriesChartProps {
  labels: string[]
  series: EnergyTimeSeriesSeries[]
  title?: string
  height?: number | string
  gridRight?: number
  referenceLines?: EnergyTimeSeriesReferenceLine[]
  /** Shaded spans behind the lines, labelled at the top. */
  highlights?: EnergyTimeSeriesHighlight[]
  className?: string
  /**
   * Samples per day (24 hourly, 96 quarter-hourly; see `inferSamplesPerDay`). When the data spans
   * more than one day the chart shows one day at a time plus a Day / Year switch. Omit for single-window data.
   */
  samplesPerDay?: number
  /** Calendar date of the first sample; enables the date picker and dated day titles. */
  startDate?: Date
  /** Controlled day index and view, for keeping several charts on the same day. Uncontrolled when omitted. */
  day?: number
  onDayChange?: (day: number) => void
  view?: EnergyTimeSeriesView
  onViewChange?: (view: EnergyTimeSeriesView) => void
  /** Hide this chart's own day controls when a parent renders one shared `DayNavigator`. */
  showDayControls?: boolean
  /** Hairline above the legend; off where the chart sits bare on a page that already parts by space. */
  legendRule?: boolean
}

/** Samples per day from the step between the first two `HH:MM` label endings (e.g. 00:00 → 00:15 gives 96). */
export function inferSamplesPerDay(labels: string[]): number | undefined {
  const minutes = (label: string | undefined) => {
    const match = label?.match(/(\d{1,2}):(\d{2})\s*$/)
    return match ? Number(match[1]) * 60 + Number(match[2]) : null
  }
  const a = minutes(labels[0])
  const b = minutes(labels[1])
  if (a == null || b == null) return undefined
  const step = (b - a + 1440) % 1440
  return step > 0 && 1440 % step === 0 ? 1440 / step : undefined
}

const DAY_MS = 86_400_000

/** Title for a day: its date when the start date is known, else the label's date part, else "Day N". */
export function formatDayTitle(day: number, startDate?: Date, firstLabel?: string): string {
  if (startDate) {
    return new Date(startDate.getTime() + day * DAY_MS).toLocaleDateString('en-GB', {
      weekday: 'short',
      day: '2-digit',
      month: 'short',
      year: 'numeric',
    })
  }
  const datePart = firstLabel?.replace(/\s*\d{1,2}:\d{2}\s*$/, '').trim()
  return datePart ? datePart : `Day ${day + 1}`
}

interface DayNavigatorProps {
  day: number
  dayCount: number
  onDayChange: (day: number) => void
  view: EnergyTimeSeriesView
  onViewChange: (view: EnergyTimeSeriesView) => void
  /** Text for the selected day (see `formatDayTitle`). */
  dayTitle: string
  startDate?: Date
  /** Label of the whole-range option; defaults to "Year" for a year of data, else "All days". */
  rangeLabel?: string
}

/** ◀ day ▶ stepper (date picker when the start date is known) plus the Day / Year switch. */
export function DayNavigator({ day, dayCount, onDayChange, view, onViewChange, dayTitle, startDate, rangeLabel }: DayNavigatorProps) {
  const selectedDate = startDate ? new Date(startDate.getTime() + day * DAY_MS) : undefined
  const pickDate = (date: Date) => {
    if (!startDate) return
    const offset = Math.round((date.getTime() - startDate.getTime()) / DAY_MS)
    onDayChange(Math.min(dayCount - 1, Math.max(0, offset)))
  }
  return (
    <div className="flex flex-wrap items-center justify-end gap-1.5">
      {view === 'day' ? (
        <div className="flex items-center gap-0.5">
          <Button type="button" variant="ghost" size="icon" aria-label="Previous day" disabled={day <= 0} onClick={() => onDayChange(day - 1)}>
            <ChevronLeft className="size-4" aria-hidden="true" />
          </Button>
          {selectedDate ? (
            <Popover>
              <PopoverTrigger asChild>
                <Button type="button" variant="ghost" size="sm" className="px-2 text-xs font-medium tabular-nums text-(--text-default)" aria-label={`Choose day, ${dayTitle}`}>
                  {dayTitle}
                </Button>
              </PopoverTrigger>
              <PopoverContent align="end" className="w-auto p-0">
                {/* Remount per day so the calendar opens on the selected month. */}
                <DatePicker key={day} value={selectedDate} onChange={pickDate} />
              </PopoverContent>
            </Popover>
          ) : (
            <span className="min-w-20 px-1 text-center text-xs font-medium tabular-nums text-(--text-default)">{dayTitle}</span>
          )}
          <Button type="button" variant="ghost" size="icon" aria-label="Next day" disabled={day >= dayCount - 1} onClick={() => onDayChange(day + 1)}>
            <ChevronRight className="size-4" aria-hidden="true" />
          </Button>
        </div>
      ) : null}
      <ToggleGroup
        size="sm"
        aria-label="Chart range"
        value={view}
        onChange={onViewChange}
        options={[
          { value: 'day', label: 'Day' },
          { value: 'year', label: rangeLabel ?? (dayCount >= 300 ? 'Year' : 'All days') },
        ]}
      />
    </div>
  )
}

function resolveTokenColor(color: string): string {
  const match = color.match(/^var\((--[^),]+)(?:,[^)]+)?\)$/)
  if (!match || typeof document === 'undefined') return color

  const resolved = getComputedStyle(document.documentElement)
    .getPropertyValue(match[1])
    .trim()
  return resolved || color
}


function normalizeValues(values: number[]): number[] | Array<number | null> {
  if (values.every((value) => Number.isFinite(value))) return values
  return values.map((value) => (Number.isFinite(value) ? value : null))
}
/** Share of the gap to the next sample the wall slants across, for tall vs small jumps. */
export const TALL_JUMP_SHARE = 0.3
export const SMALL_JUMP_SHARE = 0.3
/** Jump size (fraction of the axis range) at or below which a jump counts as small / at or above as tall. */
export const SMALL_JUMP = 0.1
export const TALL_JUMP = 0.4
/** Smallest rounded-corner size in screen pixels (clamped to half of each neighbouring segment). */
export const CORNER_PX = 2
/** On wide steps the corner grows with the step: this share of one step's pixel width. */
const CORNER_STEP_SHARE = 0.2
const CORNER_SAMPLES = 8
/** Corners smaller than this many pixels are invisible, so the square vertex is kept instead. */
export const MIN_CORNER_PX = 0.75

/** Corner size for a given step width: 24 hourly steps get round corners, 96 quarter-hour steps stay tight. */
export function cornerSizePx(pxPerStep: number, smoothing = 1): number {
  return Math.max(CORNER_PX, pxPerStep * CORNER_STEP_SHARE * smoothing)
}
/** Point counts between which the step rounding ramps from its sharpest to its full softness. */
export const FEW_POINTS = 24
export const MANY_POINTS = 60
/** Share of the full rounding (wall slant and corner size) kept on a chart of `FEW_POINTS` or fewer. */
export const FEW_POINTS_SMOOTHING = 0.3

/** Rounding strength for a chart of `count` points: few wide steps read as blobs when fully rounded. */
export function stepSmoothing(count: number): number {
  const t = Math.min(1, Math.max(0, (count - FEW_POINTS) / (MANY_POINTS - FEW_POINTS)))
  return FEW_POINTS_SMOOTHING + (1 - FEW_POINTS_SMOOTHING) * t
}
/** Fill opacity at the axis peak, for kW lines and for the SoC (%) line. */
const DEFAULT_FILL_OPACITY = 0.25
const STATE_FILL_OPACITY = 0.25
/** Share of that opacity kept at the zero baseline, so low stretches of a line still read as filled. */
export const FILL_FLOOR = 0.35

/** `#rgb` / `#rrggbb` → `rgba(…, alpha)`; any other colour string is returned unchanged. */
function withAlpha(color: string, alpha: number): string {
  const hex = color.match(/^#([0-9a-f]{3}|[0-9a-f]{6})$/i)?.[1]
  if (!hex) return color
  const full = hex.length === 3 ? hex.replace(/./g, '$&$&') : hex
  const [r, g, b] = [0, 2, 4].map((i) => parseInt(full.slice(i, i + 2), 16))
  return `rgba(${r}, ${g}, ${b}, ${alpha})`
}

function parseHex(color: string): [number, number, number] | null {
  const hex = color.match(/^#([0-9a-f]{3}|[0-9a-f]{6})$/i)?.[1]
  if (!hex) return null
  const full = hex.length === 3 ? hex.replace(/./g, '$&$&') : hex
  return [0, 2, 4].map((i) => parseInt(full.slice(i, i + 2), 16)) as [number, number, number]
}

function luminance([r, g, b]: [number, number, number]): number {
  const lin = (c: number) => {
    const s = c / 255
    return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4
  }
  return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b)
}

/** Luminance of the card a chart sits on in the dark theme (#171717). */
const DARK_CARD_LUMINANCE = 0.0086

/**
 * Text colour for a series: its hue, darkened on the light surface or lightened on the dark one just
 * enough to reach 4.5:1 contrast (bright yellow on white and deep red on black are otherwise unreadable).
 */
function readableTextColor(color: string, isDark: boolean): string {
  const rgb = parseHex(color)
  if (!rgb) return color
  const target = isDark ? 255 : 0
  for (let k = 0; k <= 20; k++) {
    const mixed = rgb.map((c) => Math.round(c + (target - c) * k * 0.05)) as [number, number, number]
    const contrast = isDark
      ? (luminance(mixed) + 0.05) / (DARK_CARD_LUMINANCE + 0.05)
      : 1.05 / (luminance(mixed) + 0.05)
    if (contrast >= 4.5) return `rgb(${mixed.join(', ')})`
  }
  return color
}

/**
 * Vertical gradient for an area that fills from the line to 0. Opacity follows height on the
 * shared axis (`axisPeak` = largest |value| of any visible line on that axis), so equal heights get
 * equal fill across every line, and never drops below `FILL_FLOOR` × alpha at the baseline.
 * Gradient offsets are relative to the area's bounding box, which spans [min(0, low), max(0, high)].
 */
export function fadeFill(color: string, values: number[], alpha: number, axisPeak: number) {
  let high = 0
  let low = 0
  for (const value of values) {
    if (!Number.isFinite(value)) continue
    if (value > high) high = value
    if (value < low) low = value
  }
  const peak = Math.max(axisPeak, high, -low)
  const at = (height: number) => {
    const share = peak > 0 ? Math.abs(height) / peak : 0
    return +(alpha * (FILL_FLOOR + (1 - FILL_FLOOR) * share)).toFixed(4)
  }
  const zero = high - low > 0 ? high / (high - low) : 1
  return {
    type: 'linear' as const,
    x: 0,
    y: 0,
    x2: 0,
    y2: 1,
    colorStops: [
      { offset: 0, color: withAlpha(color, at(high)) },
      { offset: zero, color: withAlpha(color, at(0)) },
      { offset: 1, color: withAlpha(color, at(low)) },
    ],
  }
}
/** Hover values roll to their new number quickly enough to keep up with the pointer. */
const LEGEND_SPRING = { stiffness: 260, damping: 32, mass: 0.6 }
/** -0 (e.g. a rounded -0.0004) prints as 0. */
function fixedNoNegativeZero(digits: number): (value: number) => string {
  return (value) => {
    const text = value.toFixed(digits)
    return Number(text) === 0 ? (0).toFixed(digits) : text
  }
}
const formatLegendValue = fixedNoNegativeZero(1)
/** Prices (EUR/kWh …) need 3 decimals to be readable; power, energy and % read fine with 1. */
const formatLegendPrice = fixedNoNegativeZero(3)

/** Screen pixels per data unit: one 15-minute step on x, one value unit on the series' y axis. */
export interface StepScale {
  x: number
  y: number
}

/** Wall width in steps: tall jumps switch late and steep, small ones slant a little wider. */
export function transitionShare(jump: number, axisRange: number): number {
  const rel = axisRange > 0 ? Math.abs(jump) / axisRange : 1
  const t = Math.min(1, Math.max(0, (rel - SMALL_JUMP) / (TALL_JUMP - SMALL_JUMP)))
  return SMALL_JUMP_SHARE + (TALL_JUMP_SHARE - SMALL_JUMP_SHARE) * t
}

/**
 * Replaces every interior vertex of a polyline with a quadratic Bézier corner
 * that starts and ends `CORNER_PX` screen pixels either side of the vertex
 * (less when a neighbouring segment is shorter than twice that).
 */
function roundCorners(vertices: Array<[number, number]>, scale: StepScale, smoothing: number): Array<[number, number]> {
  if (vertices.length < 3) return vertices
  const out: Array<[number, number]> = [vertices[0]]
  for (let k = 1; k < vertices.length - 1; k++) {
    const [px, py] = vertices[k - 1]
    const [vx, vy] = vertices[k]
    const [nx, ny] = vertices[k + 1]
    const inLen = Math.hypot((vx - px) * scale.x, (vy - py) * scale.y)
    const outLen = Math.hypot((nx - vx) * scale.x, (ny - vy) * scale.y)
    const size = Math.min(cornerSizePx(scale.x, smoothing), inLen / 2, outLen / 2)
    if (size < MIN_CORNER_PX) {
      out.push(vertices[k])
      continue
    }
    const ax = vx - ((vx - px) * size) / inLen
    const ay = vy - ((vy - py) * size) / inLen
    const bx = vx + ((nx - vx) * size) / outLen
    const by = vy + ((ny - vy) * size) / outLen
    for (let s = 0; s <= CORNER_SAMPLES; s++) {
      const t = s / CORNER_SAMPLES
      const u = 1 - t
      out.push([u * u * ax + 2 * u * t * vx + t * t * bx, u * u * ay + 2 * u * t * vy + t * t * by])
    }
  }
  out.push(vertices[vertices.length - 1])
  return out
}

/**
 * Step-after path: each value holds flat until the last slice of the gap, where
 * a short wall carries it to the next value, landing on that sample. Every
 * corner (plateau → wall, wall → plateau) is rounded with a fixed screen-pixel
 * radius, so opposite corners give each wall a soft S whatever the step width.
 * Without a pixel scale the steps stay square. `smoothing` (0–1, see `stepSmoothing`) scales the wall slant
 * and the corner size.
 */
export function toSmoothStepPoints(
  values: Array<number | null>,
  scale: StepScale | null,
  axisRange: number,
  smoothing = 1,
): Array<[number, number | null]> {
  const n = values.length
  const pts: Array<[number, number | null]> = []
  if (n === 0) return pts

  if (scale == null || !(scale.x > 0) || !(scale.y > 0)) {
    pts.push([0, values[0]])
    for (let i = 1; i < n; i++) {
      if (values[i] !== values[i - 1]) pts.push([i, values[i - 1]], [i, values[i]])
    }
    const last = pts[pts.length - 1]
    if (last[0] !== n - 1 || last[1] !== values[n - 1]) pts.push([n - 1, values[n - 1]])
    return pts
  }

  // Build corner vertices per unbroken run of values, round them, and keep nulls as gaps.
  let run: Array<[number, number]> = []
  const flush = (lastIndex: number) => {
    if (run.length === 0) return
    const [endX, endY] = run[run.length - 1]
    if (endX < lastIndex) run.push([lastIndex, endY])
    // A long run can hold hundreds of thousands of points; spreading them into push() overflows the stack.
    for (const point of roundCorners(run, scale, smoothing)) pts.push(point)
    run = []
  }
  for (let i = 0; i < n; i++) {
    const value = values[i]
    if (value == null) {
      flush(i - 1)
      pts.push([i, null])
      continue
    }
    const prev = run.length > 0 ? values[i - 1] : null
    if (prev == null) {
      run.push([i, value])
      continue
    }
    if (value === prev) continue
    const share = transitionShare(value - prev, axisRange) * smoothing
    const w = share * scale.x >= 0.5 ? share : 0
    run.push([i - w, prev], [i, value])
  }
  flush(n - 1)
  return pts
}

/** Pixels per step on x and per value unit on each y axis, read from the laid-out chart. */
interface ChartScale {
  x: number
  y: [number, number]
}

function readStepScale(chart: ECharts): ChartScale | null {
  if (chart.isDisposed()) return null
  const span = (finder: { xAxisIndex: number } | { yAxisIndex: number }) => {
    const a = chart.convertToPixel(finder, 0)
    const b = chart.convertToPixel(finder, 1)
    if (typeof a !== 'number' || typeof b !== 'number') return null
    const d = Math.abs(b - a)
    return Number.isFinite(d) && d > 0 ? d : null
  }
  const x = span({ xAxisIndex: 0 })
  const y0 = span({ yAxisIndex: 0 })
  const y1 = span({ yAxisIndex: 1 }) ?? y0
  if (x == null || y0 == null || y1 == null) return null
  return { x, y: [y0, y1] }
}

function sameStepScale(a: ChartScale | null, b: ChartScale | null) {
  if (a == null || b == null) return a === b
  const close = (p: number, q: number) => Math.abs(p - q) <= Math.max(0.01, p * 0.005)
  return close(a.x, b.x) && close(a.y[0], b.y[0]) && close(a.y[1], b.y[1])
}

/** Axis numbers use the app's monospace font so each y-axis column has a predictable width. */
const AXIS_FONT_SIZE = 11
/** Monospace glyphs are ~0.6 em wide. */
const AXIS_CHAR_PX = AXIS_FONT_SIZE * 0.6
/** ECharts' default gap between an axis line and its labels. */
const AXIS_LABEL_MARGIN = 8

function monoFontFamily(): string {
  if (typeof document === 'undefined') return 'monospace'
  const style = getComputedStyle(document.documentElement)
  const value = style.getPropertyValue('--font-figures').trim() || style.getPropertyValue('--font-mono').trim()
  return value || 'monospace'
}

type AxisLabelChars = [number, number]

/** Longest tick label (in characters) actually drawn on each y axis, once the chart has laid out. */
function readAxisLabelChars(chart: ECharts): AxisLabelChars | null {
  if (chart.isDisposed()) return null
  // `getModel` is not in the public typings, but it is the only way to read the ticks ECharts chose.
  const model = (chart as unknown as {
    getModel?: () => { getComponent: (type: string, index: number) => { axis?: { getViewLabels: () => Array<{ formattedLabel: string }> } } | undefined }
  }).getModel?.()
  if (!model) return null
  const longest = (index: number) => {
    const labels = model.getComponent('yAxis', index)?.axis?.getViewLabels() ?? []
    return labels.reduce((max, label) => Math.max(max, String(label.formattedLabel).length), 0)
  }
  return [longest(0), longest(1)]
}
/** Pointer mapped to the nearest 15-minute sample, or null off the axis. */
function readPointerIndex(chart: ECharts, event: { offsetX: number }, maxIndex: number): number | null {
  if (!Number.isFinite(event.offsetX) || maxIndex < 0) return null
  const converted = chart.convertFromPixel({ xAxisIndex: 0 }, event.offsetX)
  const value = Array.isArray(converted) ? converted[0] : converted
  if (typeof value !== 'number' || !Number.isFinite(value)) return null
  return Math.max(0, Math.min(maxIndex, Math.round(value)))
}

/** Gap in px between the bottom of the hover rule and the top of the hover time badge. */
const HOVER_BADGE_GAP = 7

/** Where the plot ends, taken from the option the component built (never `chart.getOption()`, which deep-clones all data). */
interface HoverLayout {
  gridBottom: number
}

/** Theme tokens for the hover crosshair, time badge, and series markers (pre-resolved, zero per-frame DOM reads). */
interface HoverTheme {
  axisColor: string
  borderColor: string
  surface: string
  tooltipBg: string
  tooltipText: string
  tooltipBorder: string
}

function updateHoverGraphic(
  chart: ECharts,
  index: number | null,
  series: EnergyTimeSeriesSeries[],
  hiddenSeries: Set<string>,
  hoverTheme: HoverTheme,
  labels: string[],
  layout: HoverLayout,
) {
  if (chart.isDisposed()) return
  if (index == null) {
    chart.setOption({ graphic: [] }, { replaceMerge: ['graphic'], silent: true })
    return
  }

  const x = chart.convertToPixel({ xAxisIndex: 0 }, index)
  if (typeof x !== 'number' || !Number.isFinite(x)) return

  const height = chart.getHeight()
  // The rule ends on the plot's bottom edge and the time badge (~17 px tall) sits HOVER_BADGE_GAP px below it,
  // above the range slider when there is one.
  const lineBottom = height - layout.gridBottom
  const labelY = lineBottom + HOVER_BADGE_GAP + 8.5
  const graphics: Array<Record<string, unknown>> = [{
    id: 'energy-hover-line',
    type: 'line',
    shape: { x1: x, y1: 14, x2: x, y2: lineBottom },
    style: { stroke: hoverTheme.axisColor, opacity: 0.7, lineWidth: 1, lineDash: [] },
    silent: true,
    z: 100,
  }]

  if (labels && labels[index]) {
    graphics.push({
      id: 'energy-hover-label',
      type: 'text',
      style: {
        text: labels[index],
        x,
        y: labelY,
        textAlign: 'center',
        textVerticalAlign: 'middle',
        fill: hoverTheme.tooltipText,
        fontSize: 11,
        fontWeight: 'bold',
        backgroundColor: hoverTheme.tooltipBg,
        padding: [3, 6],
        borderRadius: 4,
        borderColor: hoverTheme.tooltipBorder,
        borderWidth: 1,
      },
      silent: true,
      z: 102,
    })
  }

  const { surface } = hoverTheme
  for (const item of series) {
    if (hiddenSeries.has(item.id)) continue
    // A band marks both of its bounds.
    const points = item.lower ? [['lo', item.lower[index]], ['hi', item.values[index]]] as const : [['', item.values[index]]] as const
    for (const [suffix, value] of points) {
      if (!Number.isFinite(value)) continue
      const y = chart.convertToPixel({ yAxisIndex: item.axis === 'state' ? 1 : 0 }, value)
      if (typeof y !== 'number' || !Number.isFinite(y)) continue
      graphics.push({
        id: `energy-hover-point-${item.id}${suffix}`,
        type: 'circle',
        shape: { cx: x, cy: y, r: 2.5 },
        // Hollow ring: the centre takes the chart surface colour so the line doesn't show through.
        style: { fill: surface, stroke: item.color, lineWidth: 1.25 },
        silent: true,
        z: 101,
      })
    }
  }

  chart.setOption(
    { graphic: graphics },
    { replaceMerge: ['graphic'], silent: true },
  )
}


const FULL_ZOOM = { start: 0, end: 100 }

export function EnergyTimeSeriesChart({
  labels: allLabels,
  series,
  title,
  height = '100%',
  gridRight = 4,
  referenceLines,
  highlights,
  className,
  samplesPerDay,
  startDate,
  day: dayProp,
  onDayChange,
  view: viewProp,
  onViewChange,
  showDayControls = true,
  legendRule = true,
}: EnergyTimeSeriesChartProps) {
  const [hiddenSeries, setHiddenSeries] = useState<Set<string>>(() => new Set())
  const link = useEnergyTimeSeriesLink()
  const linkedTime = link?.[0]
  const setLinkedTime = link?.[1]
  const [innerCursor, setInnerCursor] = useState<ChartCursor | null>(null)
  const [chartScale, setChartScale] = useState<ChartScale | null>(null)
  const [axisLabelChars, setAxisLabelChars] = useState<AxisLabelChars | null>(null)
  const chartRef = useRef<ECharts | null>(null)
  const hoverResizeObserverRef = useRef<ResizeObserver | null>(null)
  const { axisColor, borderColor, gridColor, isDark, surface, tooltipBg, tooltipBorder, tooltipText } = useChartTheme()
  const hoverTheme = useMemo<HoverTheme>(
    () => ({ axisColor, borderColor, surface, tooltipBg, tooltipBorder, tooltipText }),
    [axisColor, borderColor, surface, tooltipBg, tooltipBorder, tooltipText],
  )

  // ── Day / Year window ───────────────────────────────────────────────────────
  const perDay = samplesPerDay != null && samplesPerDay > 0 && samplesPerDay < allLabels.length ? samplesPerDay : allLabels.length
  const dayCount = perDay > 0 ? Math.ceil(allLabels.length / perDay) : 0
  const multiDay = dayCount > 1
  const [innerDay, setInnerDay] = useState(0)
  const [innerView, setInnerView] = useState<EnergyTimeSeriesView>('day')
  const day = Math.min(Math.max(0, dayProp ?? linkedTime?.day ?? innerDay), Math.max(0, dayCount - 1))
  const view: EnergyTimeSeriesView = multiDay ? (viewProp ?? linkedTime?.view ?? innerView) : 'day'
  const isYear = view === 'year'
  const setDay = (next: number) => {
    const clamped = Math.min(Math.max(0, next), Math.max(0, dayCount - 1))
    if (setLinkedTime) {
      setLinkedTime((time) => ({ ...time, day: clamped, cursor: null, zoom: null }))
    } else {
      setInnerCursor(null)
      setInnerZoom(null)
      if (dayProp === undefined) setInnerDay(clamped)
    }
    onDayChange?.(clamped)
  }
  const setView = (next: EnergyTimeSeriesView) => {
    if (setLinkedTime) {
      setLinkedTime((time) => ({ ...time, view: next, cursor: null, zoom: null }))
    } else {
      setInnerCursor(null)
      setInnerZoom(null)
      if (viewProp === undefined) setInnerView(next)
    }
    onViewChange?.(next)
  }
  const windowFrom = isYear ? 0 : day * perDay
  const windowTo = isYear ? allLabels.length : Math.min(allLabels.length, windowFrom + perDay)
  // The group contains charts on one run's sampling grid. Different cadences or
  // partial windows must not read each other's cursor or percentage zoom.
  const windowKey = `${perDay}:${windowFrom}:${windowTo}`
  const labels = useMemo(() => allLabels.slice(windowFrom, windowTo), [allLabels, windowFrom, windowTo])
  // Only Year view zooms; a new window always opens fully zoomed out.
  const showRangeControl = isYear
  const [innerZoom, setInnerZoom] = useState<KeyedZoom | null>(null)
  const zoom = linkedTime ? linkedTime.zoom : innerZoom
  const zoomWindow = zoom?.key === windowKey ? zoom : FULL_ZOOM
  const cursor = linkedTime ? linkedTime.cursor : innerCursor
  const lastHoverIndex = cursor?.key === windowKey ? cursor.index : null
  const hoverIndex = cursor?.active ? lastHoverIndex : null

  function setZoomWindow(next: { start: number; end: number }) {
    const update = (previous: KeyedZoom | null) =>
      previous?.key === windowKey && previous.start === next.start && previous.end === next.end
        ? previous : { key: windowKey, ...next }
    if (setLinkedTime) {
      setLinkedTime((time) => {
        const zoom = update(time.zoom)
        return zoom === time.zoom ? time : { ...time, zoom }
      })
    } else setInnerZoom(update)
  }

  function moveCursor(index: number | null) {
    const update = (previous: ChartCursor | null): ChartCursor | null => {
      if (index == null) {
        return previous?.key === windowKey && previous.active ? { ...previous, active: false } : previous
      }
      if (previous?.key === windowKey && previous.index === index && previous.active) return previous
      return { key: windowKey, index, active: true }
    }
    if (setLinkedTime) {
      setLinkedTime((time) => {
        const cursor = update(time.cursor)
        return cursor === time.cursor ? time : { ...time, cursor }
      })
    } else setInnerCursor(update)
  }

  const resolvedSeries = useMemo(
    () => series
      // A series with no finite sample anywhere (e.g. a battery-state column the source never sends)
      // would only add a line at nothing and a legend entry stuck on "—".
      .filter((item) => item.values.some((value) => Number.isFinite(value)))
      .map((item) => {
        const color = resolveTokenColor(item.color)
        const format = item.unit.includes('/') ? formatLegendPrice : formatLegendValue
        let lo = Infinity
        let hi = -Infinity
        for (const value of [...item.values, ...(item.lower ?? [])]) {
          if (!Number.isFinite(value)) continue
          if (value < lo) lo = value
          if (value > hi) hi = value
        }
        const values = item.values.slice(windowFrom, windowTo)
        return {
          ...item,
          color,
          negativeColor: item.negativeColor ? resolveTokenColor(item.negativeColor) : undefined,
          values,
          /** Energy over the shown window, as number and unit. */
          total: item.energyTotal && samplesPerDay
            ? formatEnergy((values.reduce((sum, kw) => sum + kw, 0) * 24) / samplesPerDay).split(' ')
            : null,
          lower: item.lower?.slice(windowFrom, windowTo),
          format,
          textColor: readableTextColor(color, isDark),
          /** Legend number width (monospace ch), sized once from the whole series so hovering never reflows. */
          valueChars: Math.max(format(lo).length, format(hi).length, 3),
        }
      }),
    [isDark, samplesPerDay, series, windowFrom, windowTo],
  )
  const hoverStateRef = useRef({
    hoverIndex,
    resolvedSeries,
    hiddenSeries,
    hoverTheme,
    labels,
    layout: { gridBottom: 48 } as HoverLayout,
    moveCursor,
    /** In Year view a click opens that sample's day. */
    openDayAt: null as ((index: number) => void) | null,
  })

  const hasData = useMemo(
    () => labels.length > 0 && resolvedSeries.some((item) =>
      item.values.some((value) => Number.isFinite(value)),
    ),
    [labels.length, resolvedSeries],
  )

  const chartOption = useMemo<EChartsOption | null>(() => {
    if (!hasData) return null

    const selected = Object.fromEntries(
      resolvedSeries.map((item) => [item.id, !hiddenSeries.has(item.id)]),
    )
    // Jump size is judged against the visible spread of the axis the series shares.
    const axisRanges: [number, number] = [0, 0]
    for (const axisIndex of [0, 1] as const) {
      let lo = 0
      let hi = 0
      for (const item of resolvedSeries) {
        if ((item.axis === 'state' ? 1 : 0) !== axisIndex || hiddenSeries.has(item.id)) continue
        for (const v of [...item.values, ...(item.lower ?? [])]) {
          if (!Number.isFinite(v)) continue
          if (v < lo) lo = v
          if (v > hi) hi = v
        }
      }
      axisRanges[axisIndex] = hi - lo
    }
    // Only the zoomed window (plus one sample either side) is turned into a rounded path; dataZoom would
    // drop the rest anyway, and a year of rounded steps is ~150k points per series.
    const lastIndex = labels.length - 1
    const visibleFrom = Math.max(0, Math.floor((zoomWindow.start / 100) * lastIndex) - 1)
    const visibleTo = Math.min(labels.length, Math.ceil((zoomWindow.end / 100) * lastIndex) + 2)
    // Fill strength is scaled per axis, so lines sharing an axis get the same opacity at the same height.
    const axisPeaks: [number, number] = [0, 0]
    for (const item of resolvedSeries) {
      if (hiddenSeries.has(item.id)) continue
      const axisIndex = item.axis === 'state' ? 1 : 0
      for (let i = visibleFrom; i < visibleTo; i++) {
        const v = Math.abs(item.values[i])
        if (Number.isFinite(v) && v > axisPeaks[axisIndex]) axisPeaks[axisIndex] = v
      }
    }
    const lineSeries = resolvedSeries.filter((item) => item.kind !== 'bar' && item.lower == null)
    const smoothing = stepSmoothing(visibleTo - visibleFrom)
    const stepScale = (yAxisIndex: 0 | 1) => (chartScale && !isYear ? { x: chartScale.x, y: chartScale.y[yAxisIndex] } : null)
    const baseOption = buildVisualizationChartOption({
      labels,
      series: lineSeries.map((item) => {
        const yAxisIndex = item.axis === 'state' ? 1 : 0
        const path = toSmoothStepPoints(
          normalizeValues(item.values.slice(visibleFrom, visibleTo)),
          // Year view stays square: a year of rounded corners is heavy and invisible at that scale.
          chartScale && !isYear ? { x: chartScale.x, y: chartScale.y[yAxisIndex] } : null,
          axisRanges[yAxisIndex],
          smoothing,
        )
        return {
          id: item.id,
          name: item.label,
          data: visibleFrom === 0 ? path : path.map(([x, y]): [number, number | null] => [x + visibleFrom, y]),
          color: item.color,
          unit: item.unit,
          axis: item.axis,
          yAxisIndex,
          smooth: false,
          lineWidth: 1.75,
          dashed: item.dashed,
          // Every area fades from the line's peak to transparent at zero instead of a flat wash;
          // fillOpacity 0 drops the area (overlays of many runs/algorithms would stack into a slab).
          ...(() => {
            const fill = item.fillOpacity ?? (item.axis === 'state' ? STATE_FILL_OPACITY : DEFAULT_FILL_OPACITY)
            // Across a whole year the fades pile into an opaque band, so Year view draws lines only.
            if (fill <= 0 || isYear) return {}
            return {
              areaOpacity: 1,
              areaColor: fadeFill(
                item.color,
                // dataZoom drops points outside the window, so the drawn area (and its gradient box)
                // only spans the visible samples; size the fade to the same span.
                item.values.slice(visibleFrom, visibleTo),
                fill,
                axisPeaks[yAxisIndex],
              ),
            }
          })(),
        }
      }),
      selected: Object.fromEntries(lineSeries.map((item) => [item.id, selected[item.id]])),
      zoomWindow,
      showDataZoom: showRangeControl,
      showLegend: false,
      gridRight,
      axisColor,
      gridColor,
      zeroLineColor: gridColor,
    })
    const baseXAxis = (baseOption.xAxis ?? {}) as { axisLabel?: Record<string, unknown> }
    const baseYAxes = (Array.isArray(baseOption.yAxis) ? baseOption.yAxis : []) as Array<Record<string, unknown>>
    // Each axis names the units of its series once; mixed units (e.g. SoC % and SoE kWh) are joined.
    const axisUnitList = [0, 1].map((axisIndex) => [
      ...new Set(resolvedSeries.filter((item) => (item.axis === 'state' ? 1 : 0) === axisIndex).map((item) => item.unit)),
    ])
    const axisUnits = [axisUnitList[0].join(' / ') || 'kW', axisUnitList[1].join(' / ') || '%']
    // Only a pure-% axis is pinned to 0–100; anything else scales to its data.
    const statePercentOnly = axisUnitList[1].length === 1 && axisUnitList[1][0] === '%'
    const axisHasVisible = [0, 1].map((axisIndex) =>
      resolvedSeries.some((item) => (item.axis === 'state' ? 1 : 0) === axisIndex && !hiddenSeries.has(item.id)),
    )
    // Grid lines normally follow the kW axis; when every kW line is filtered out the % axis draws them instead.
    const gridAxis = axisHasVisible[0] || !axisHasVisible[1] ? 0 : 1
    // Axis numbers and unit names share a monospace font, so both columns have exact widths. Each unit name is
    // centred over its number column: ECharts centres an end-placed name on the axis line, so it is pushed
    // outwards by the label margin plus half the widest label (padding on one side shifts a centred box by half).
    const monoFont = monoFontFamily()
    const labelWidth = (index: number) => (axisLabelChars?.[index] ?? 0) * AXIS_CHAR_PX
    const nameShift = (index: number) => Math.round(AXIS_LABEL_MARGIN + labelWidth(index) / 2)
    // Side margins only need to catch a unit name wider than its number column; containLabel covers the numbers.
    const sideMargin = (index: number) => {
      const nameWidth = axisHasVisible[index] ? axisUnits[index].length * AXIS_CHAR_PX : 0
      return Math.max(4, Math.ceil((nameWidth - labelWidth(index)) / 2) + 4)
    }

    return {
      ...baseOption,
      // Extra top room for the unit names that sit above each value axis; the sides stay tight so the plot is wide.
      grid: {
        ...(baseOption.grid as object),
        top: 30,
        // Room under the plot for the hover time badge; the range slider needs its own space below that.
        bottom: showRangeControl ? (baseOption.grid as { bottom: number }).bottom : HOVER_BADGE_GAP + 22,
        left: sideMargin(0),
        right: Math.max(gridRight, sideMargin(1)),
      },
      xAxis: {
        ...baseXAxis,
        axisLabel: {
          show: false,
        },
        axisLine: { show: false },
        axisTick: { show: false },
      },
      // Side labels carry numbers only; each axis names its unit once, above its number column.
      yAxis: baseYAxes.map((axis, index) => {
        const { min: _min, max: _max, ...rest } = axis
        const shift = 2 * nameShift(index)
        const fixedPercentAxis = index === 1 && statePercentOnly
        return {
          ...(index === 1 && !statePercentOnly ? rest : axis),
          // Leave subtle top headroom on auto-scaled value axes so peak lines (e.g. flat tariffs) never clip the top border.
          ...(!fixedPercentAxis ? { boundaryGap: [0, '8%'] as [number, string] } : {}),
          // An axis with no visible lines has a meaningless scale, so drop its numbers and unit.
          name: axisHasVisible[index] ? axisUnits[index] : '',
          nameLocation: 'end',
          nameGap: 12,
          nameTextStyle: {
            fontSize: AXIS_FONT_SIZE,
            fontFamily: monoFont,
            color: axisColor,
            align: 'center',
            padding: index === 0 ? [0, shift, 0, 0] : [0, 0, 0, shift],
          },
          axisLabel: {
            ...(axis.axisLabel as object),
            formatter: '{value}',
            fontSize: AXIS_FONT_SIZE,
            fontFamily: monoFont,
            margin: AXIS_LABEL_MARGIN,
            show: axisHasVisible[index],
          },
          splitLine: { show: index === gridAxis, lineStyle: { color: gridColor, type: 'dashed' } },
        }
      }),
      series: [
        // Interval bands sit under the lines; bars rise from the zero line. Both are custom series on the same
        // value x axis as the rounded-step lines, so they share its scale, zoom window and clipping.
        ...resolvedSeries.flatMap((item) => {
          if (item.lower == null || hiddenSeries.has(item.id)) return [] as SeriesOption[]
          const yAxisIndex = item.axis === 'state' ? 1 : 0
          const lower = item.lower
          const upper = item.values
          const data: Array<[number, number, number]> = []
          for (let i = visibleFrom; i < visibleTo; i++) {
            if (Number.isFinite(lower[i]) && Number.isFinite(upper[i])) data.push([i, lower[i], upper[i]])
          }
          // Unbroken runs of samples where both bounds exist; a missing bound leaves a gap, never a drop to 0.
          const runs: Array<[number, number]> = []
          for (let i = visibleFrom; i < visibleTo; i++) {
            if (!(Number.isFinite(lower[i]) && Number.isFinite(upper[i]))) continue
            const last = runs[runs.length - 1]
            if (last && last[1] === i - 1) last[1] = i
            else runs.push([i, i])
          }
          const polygons = runs.map(([from, to]) => {
            const top = toSmoothStepPoints(upper.slice(from, to + 1), stepScale(yAxisIndex), axisRanges[yAxisIndex], smoothing)
            const bottom = toSmoothStepPoints(lower.slice(from, to + 1), stepScale(yAxisIndex), axisRanges[yAxisIndex], smoothing)
            return [...top, ...bottom.reverse()].map(([x, y]): [number, number] => [x + from, y as number])
          })
          return [{
            id: item.id,
            name: item.label,
            type: 'custom' as const,
            yAxisIndex,
            z: 5,
            silent: true,
            clip: true,
            encode: { x: 0, y: [1, 2] },
            data,
            renderItem: (params: { dataIndexInside: number }, api: { coord: (point: [number, number]) => number[] }) => {
              if (params.dataIndexInside !== 0) return null
              return {
                type: 'group',
                children: polygons.map((points) => ({
                  type: 'polygon',
                  shape: { points: points.map((point) => api.coord(point)) },
                  style: { fill: item.color, opacity: item.fillOpacity ?? 0.2 },
                })),
              }
            },
          }] as unknown as SeriesOption[]
        }),
        ...resolvedSeries.flatMap((item) => {
          if (item.kind !== 'bar' || hiddenSeries.has(item.id)) return [] as SeriesOption[]
          const data: Array<[number, number]> = []
          for (let i = visibleFrom; i < visibleTo; i++) {
            if (Number.isFinite(item.values[i])) data.push([i, item.values[i]])
          }
          return [{
            id: item.id,
            name: item.label,
            type: 'custom' as const,
            yAxisIndex: item.axis === 'state' ? 1 : 0,
            z: 8,
            silent: true,
            clip: true,
            encode: { x: 0, y: 1 },
            data,
            renderItem: (
              _params: unknown,
              api: { value: (dim: number) => number; coord: (point: [number, number]) => number[]; size: (value: [number, number]) => number[] },
            ) => {
              const x = api.value(0)
              const value = api.value(1)
              const [px, py] = api.coord([x, value])
              const [, zeroY] = api.coord([x, 0])
              // 60% of one step, at least 1px, so a year of bars still reads as a band of ticks.
              const width = Math.max(1, api.size([1, 0])[0] * 0.6)
              return {
                type: 'rect',
                shape: { x: px - width / 2, y: Math.min(py, zeroY), width, height: Math.abs(zeroY - py), r: [1.5, 1.5, 1.5, 1.5] },
                style: { fill: value < 0 && item.negativeColor ? item.negativeColor : item.color, opacity: item.fillOpacity ?? 0.75 },
              }
            },
          }] as unknown as SeriesOption[]
        }),
        ...(Array.isArray(baseOption.series) ? baseOption.series : []),
        // Highlighted spans ride on a data-less carrier series too, behind everything.
        ...((highlights && highlights.length > 0
          ? [{
              id: 'energy-highlights',
              type: 'line' as const,
              data: [],
              silent: true,
              z: 0,
              markArea: {
                silent: true,
                label: { position: 'insideTop' as const, fontSize: 10, color: axisColor, distance: 4 },
                data: highlights
                  .map((h) => {
                    // Clamp to the drawn window; step sample i spans x = i … i + 1 (the last one ends at n - 1).
                    const from = Math.max(h.from, windowFrom) - windowFrom
                    const to = Math.min(h.to + 1, windowTo - 1) - windowFrom
                    if (to <= from) return null
                    return [
                      {
                        xAxis: from,
                        name: h.label,
                        itemStyle: { color: resolveTokenColor(h.color), opacity: h.opacity ?? 0.08 },
                        label: { position: h.labelPosition ?? 'insideTop' },
                      },
                      { xAxis: to },
                    ]
                  })
                  .filter((pair) => pair != null),
              },
            }]
          : []) as unknown as SeriesOption[]),
        // Reference lines ride on data-less carrier series, one per axis, so they never enter hover or the legend.
        ...(['power', 'state'] as const).flatMap((axis) => {
          const lines = (referenceLines ?? []).filter((line) => line.axis === axis)
          if (lines.length === 0) return []
          return [{
            id: `energy-reference-${axis}`,
            type: 'line' as const,
            yAxisIndex: axis === 'state' ? 1 : 0,
            data: [],
            silent: true,
            markLine: {
              silent: true,
              symbol: 'none',
              data: lines.map((line) => ({
                yAxis: line.value,
                lineStyle: { color: axisColor, type: 'dashed' as const, width: 1, opacity: 0.7 },
                label: {
                  formatter: line.label,
                  position: 'insideEndTop' as const,
                  fontSize: 10,
                  color: axisColor,
                  backgroundColor: surface,
                  padding: [2, 4],
                  borderRadius: 3,
                },
              })),
            },
          }]
        }),
      ],
    }
  }, [
    axisColor,
    gridColor,
    gridRight,
    surface,
    axisLabelChars,
    hasData,
    hiddenSeries,
    labels,
    chartScale,
    resolvedSeries,
    referenceLines,
    highlights,
    windowFrom,
    windowTo,
    isYear,
    showRangeControl,
    zoomWindow,
  ])
  const gridBottom = (chartOption?.grid as { bottom?: unknown } | undefined)?.bottom
  const hoverLayout = useMemo<HoverLayout>(
    () => ({ gridBottom: typeof gridBottom === 'number' ? gridBottom : 48 }),
    [gridBottom],
  )
  // Pointer handlers read the latest render's state; sync it after commit, not during render.
  useLayoutEffect(() => {
    hoverStateRef.current = {
      hoverIndex,
      resolvedSeries,
      hiddenSeries,
      hoverTheme,
      labels,
      layout: hoverLayout,
      moveCursor,
      openDayAt: isYear ? (index: number) => {
        setDay(Math.floor(index / perDay))
        setView('day')
      } : null,
    }
  })
  useEffect(() => {
    if (!chartRef.current) return
    updateHoverGraphic(chartRef.current, hoverIndex, resolvedSeries, hiddenSeries, hoverTheme, labels, hoverLayout)
  }, [chartOption, hiddenSeries, hoverIndex, hoverLayout, hoverTheme, labels, resolvedSeries])
  useEffect(() => {
    if (chartOption !== null) return
    hoverResizeObserverRef.current?.disconnect()
    hoverResizeObserverRef.current = null
    chartRef.current = null
  }, [chartOption])

  useEffect(() => () => {
    hoverResizeObserverRef.current?.disconnect()
    hoverResizeObserverRef.current = null
    chartRef.current = null
  }, [])


  function toggleSeries(id: string) {
    setHiddenSeries((current) => {
      const next = new Set(current)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })
  }
  return (
    <section
      className={cn('relative flex min-h-0 flex-col overflow-hidden rounded-[var(--radius-lg)] border border-(--border-subtle) bg-(--surface-default) p-3', className)}
      aria-label={title ?? 'Energy time series chart'}
    >
      <div className="flex shrink-0 items-center justify-between gap-4 px-1 pb-2">
        {title ? (
          <h3 className="text-sm font-semibold tracking-tight text-(--text-default)">{title}</h3>
        ) : <span />}
        {multiDay && showDayControls ? (
          <DayNavigator
            day={day}
            dayCount={dayCount}
            onDayChange={setDay}
            view={view}
            onViewChange={setView}
            dayTitle={formatDayTitle(day, startDate, allLabels[day * perDay])}
            startDate={startDate}
          />
        ) : null}
      </div>
      {chartOption ? (
        <div className="min-h-0 min-w-0 flex-1">
          <EChartsBase
            option={chartOption}
            height={height}
            onChartReady={(chart) => {
              chartRef.current = chart
              // zrender events fire anywhere on the canvas, unlike series-level events.
              const zr = chart.getZr()
              zr.on('mousemove', (event) => {
                if (chartRef.current !== chart) return
                const inGrid = chart.containPixel('grid', [event.offsetX, event.offsetY])
                const maxIndex = hoverStateRef.current.labels.length - 1
                hoverStateRef.current.moveCursor(inGrid ? readPointerIndex(chart, event, maxIndex) : null)
              })
              zr.on('globalout', () => {
                if (chartRef.current === chart) hoverStateRef.current.moveCursor(null)
              })
              // Year view: clicking a sample drills into that day.
              zr.on('click', (event) => {
                const { openDayAt, labels: shown } = hoverStateRef.current
                if (chartRef.current !== chart || !openDayAt) return
                if (!chart.containPixel('grid', [event.offsetX, event.offsetY])) return
                const index = readPointerIndex(chart, event, shown.length - 1)
                if (index != null) openDayAt(index)
              })
              hoverResizeObserverRef.current?.disconnect()
              if (typeof ResizeObserver !== 'undefined') {
                const observer = new ResizeObserver(() => {
                  const state = hoverStateRef.current
                  if (chartRef.current !== chart || state.hoverIndex == null) return
                  updateHoverGraphic(
                    chart,
                    state.hoverIndex,
                    state.resolvedSeries,
                    state.hiddenSeries,
                    state.hoverTheme,
                    state.labels,
                    state.layout,
                  )
                })
                observer.observe(chart.getDom())
                hoverResizeObserverRef.current = observer
              }
            }}
            onEvents={{
              datazoom: (event) => {
                const nextWindow = readDataZoomWindow(event)
                if (nextWindow) setZoomWindow(nextWindow)
              },
              finished: () => {
                const chart = chartRef.current
                if (!chart) return
                const next = readStepScale(chart)
                setChartScale((current) => (sameStepScale(current, next) ? current : next))
                const chars = readAxisLabelChars(chart)
                setAxisLabelChars((current) =>
                  chars && current && chars[0] === current[0] && chars[1] === current[1] ? current : chars,
                )
              },
            }}
          />
        </div>
      ) : (
        <div className="flex min-h-36 flex-1 items-center justify-center rounded-[var(--radius-sm)] border border-dashed border-(--border-subtle) bg-(--surface-50) text-sm text-(--text-muted)">
          No data
        </div>
      )}
      {hasData ? (
        // Each item is one line: dot, coloured name, then the coloured number + unit. Names cap at 22 characters
        // (full name on hover) and the number slot is sized from the series' own extremes, so hovering never
        // reflows the row. When the items don't fit (narrow cards) they wrap onto a second line. On a phone every item
        // would take a line of its own and squeeze the plot, so there they stay on one line that scrolls sideways.
        <div className={cn('flex shrink-0 flex-wrap items-center gap-x-2.5 gap-y-1 px-1 pt-2 max-sm:flex-nowrap max-sm:overflow-x-auto max-sm:pb-1 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden', legendRule && 'border-t border-(--border-subtle)')} aria-label="Chart series filter">
          {resolvedSeries.map((item) => {
            const isVisible = !hiddenSeries.has(item.id)
            const shownIndex = hoverIndex ?? lastHoverIndex
            const shownValue = shownIndex == null ? null : item.values[shownIndex]
            const shownLower = shownIndex == null || !item.lower ? null : item.lower[shownIndex]
            const hasValue = typeof shownValue === 'number' && Number.isFinite(shownValue) && (!item.lower || (typeof shownLower === 'number' && Number.isFinite(shownLower)))
            const idle = hoverIndex == null || !hasValue
            return (
              <Button
                key={item.id}
                type="button"
                variant="ghost"
                size="sm"
                aria-label={`Toggle ${item.label} visibility`}
                aria-pressed={isVisible}
                onClick={() => toggleSeries(item.id)}
                className={cn(
                  'h-8 shrink-0 items-center justify-start gap-1.5 rounded-[var(--radius-sm)] px-2 transition-colors hover:bg-(--interactive-ghost-hover)',
                  !isVisible && 'opacity-40',
                )}
              >
                <span
                  aria-hidden="true"
                  className={cn('size-2 shrink-0', item.lower || item.kind === 'bar' ? 'rounded-[2px]' : 'rounded-full')}
                  style={{ backgroundColor: item.color, opacity: item.lower ? 0.45 : 1 }}
                />
                <span
                  className="max-w-[22ch] truncate text-xs font-semibold"
                  style={{ color: item.textColor }}
                  title={item.label}
                >
                  {item.label}
                </span>
                {/* Number cell stays sized to the series' widest value so hovering never reflows the row;
                    idle dash hugs the label on the left rather than floating across empty width. An energy total
                    shares the cell, so the item is as wide as the wider of the two. */}
                <span className="ml-0.5 inline-grid items-baseline tabular-nums">
                  {item.total ? (
                    <span aria-hidden={!idle} className={cn('text-left [grid-area:1/1]', !idle && 'invisible')}>
                      <span className="text-sm font-semibold leading-none" style={{ color: item.textColor }}>{item.total[0]}</span>
                      {' '}
                      <span className="text-[11px] font-medium text-(--text-muted)">{item.total[1]}</span>
                    </span>
                  ) : null}
                  <span className="inline-flex items-baseline [grid-area:1/1]">
                    <span className="inline-grid text-sm font-semibold leading-none" style={{ width: `${item.lower ? item.valueChars * 2 + 3 : item.valueChars}ch` }}>
                      <span aria-hidden={idle} className={cn('text-right [grid-area:1/1]', idle && 'invisible')}>
                        {/* The number stays mounted after the pointer leaves so the next hover rolls from it. */}
                        {hasValue && item.lower ? (
                          <span style={{ color: item.textColor }}>
                            {item.format(shownLower as number)} – {item.format(shownValue as number)}
                          </span>
                        ) : hasValue ? (
                          <AnimatedNumber
                            value={shownValue}
                            format={item.format}
                            springOptions={LEGEND_SPRING}
                            style={{ color: item.textColor }}
                          />
                        ) : null}
                      </span>
                      {idle && !item.total ? <span className="text-left text-xs font-normal text-(--text-muted) [grid-area:1/1]">—</span> : null}
                    </span>
                    {' '}
                    <span aria-hidden={idle} className={cn('ml-0.5 text-[11px] font-medium text-(--text-muted)', idle && 'invisible')}>
                      {item.unit}
                    </span>
                  </span>
                </span>
              </Button>
            )
          })}
        </div>
      ) : null}

    </section>
  )
}
