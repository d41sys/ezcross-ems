'use client'

/** Demonstrations — LiveLineChart & LiveOverlayChart (backed by EnergyTimeSeriesChart). */

import { useMemo } from 'react'
import { cn } from '@/lib/utils'
import {
  EnergyTimeSeriesChart,
  inferSamplesPerDay,
  type EnergyTimeSeriesSeries,
} from '@/components/charts/energy-time-series-chart'

/* ══════════════════ Live Line & Multi-Run Overlay Charts (with Zoom) ══════════════════ */

export interface LiveSeries {
  values: number[]
  color: string
  name?: string
  dashed?: boolean
  unit?: string
  axis?: 'power' | 'state'
  /** 0 drops the area fill; set it on overlays of many runs so the fades don't stack. */
  fillOpacity?: number
}

/** Substation import/export with dataZoom slider and step line time series chart. */
export function LiveLineChart({
  lines,
  times,
  height = 280,
  ariaLabel,
  className,
}: {
  lines: LiveSeries[]
  /** Real x-axis labels (e.g. HH:MM). Falls back to t1..tN when omitted or length mismatch. */
  times?: string[]
  height?: number
  ariaLabel: string
  className?: string
}) {
  const { labels, series } = useMemo(() => {
    const n = Math.max(0, ...lines.map((l) => l.values.length))
    const fallback = Array.from({ length: n }, (_, i) => `t${i + 1}`)
    const hasValidTimes = times && times.length === n && times.some((t) => t && t.trim() !== '')
    const labels = hasValidTimes ? times : fallback

    const series: EnergyTimeSeriesSeries[] = lines.map((l, i) => ({
      id: `line-${i}`,
      label: l.name ?? 'Series',
      unit: l.unit ?? 'kW',
      axis: l.axis ?? 'power',
      values: l.values,
      color: l.color,
      dashed: l.dashed,
      fillOpacity: l.fillOpacity,
    }))

    return { labels, series }
  }, [lines, times])

  return (
    <div aria-label={ariaLabel}>
      <EnergyTimeSeriesChart
        labels={labels}
        series={series}
        height={height}
        samplesPerDay={inferSamplesPerDay(labels)}
        className={cn('border-0 bg-transparent p-0', className)}
      />
    </div>
  )
}

/** Multi-run overlay with dataZoom slider and zoom in/out controls. */
export function LiveOverlayChart({
  lines,
  times,
  ariaLabel = 'Load profile of selected runs',
  height = 280,
  className,
}: {
  lines: { values: number[]; color?: string; name?: string; dashed?: boolean; unit?: string; axis?: 'power' | 'state' }[]
  times?: string[]
  ariaLabel?: string
  height?: number
  className?: string
}) {
  return (
    <LiveLineChart
      ariaLabel={ariaLabel}
      height={height}
      times={times}
      className={className}
      lines={lines.map((l, i) => ({
        ...l,
        name: l.name ?? `Run ${i + 1}`,
        color: l.color && !l.color.startsWith('#') ? l.color : `var(--series-cat-${(i % 10) + 1})`,
        fillOpacity: 0,
      }))}
    />
  )
}
