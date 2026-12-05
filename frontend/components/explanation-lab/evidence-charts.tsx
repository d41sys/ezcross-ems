'use client'

import { useMemo } from 'react'
import type { EChartsOption } from 'echarts'
import { EChartsBase } from '@/components/charts/echarts-base'
import { EnergyTimeSeriesChart, type EnergyTimeSeriesSeries } from '@/components/charts/energy-time-series-chart'
import { useChartTheme } from '@/hooks/use-chart-theme'
import { formatNumber } from '@/lib/formatters'
import { formatQuantity, humanize, type ConstraintRow, type SensitivityFeature } from './evidence'

/** Plot height for a horizontal bar chart with `rows` categories. */
export const barChartHeight = (rows: number) => Math.max(160, rows * 30 + 48)

const compact = (v: number) => formatNumber(v, Math.abs(v) >= 100 ? 0 : 2)
const pad = (hour: number) => `${String(hour).padStart(2, '0')}:00`

/* ── Objective decomposition: horizontal bars, largest term first ─────────── */

export interface ObjectiveTerm {
  name: string
  value: number
  share: number
}

export function ObjectiveChart({ terms, height }: { terms: ObjectiveTerm[]; height?: number }) {
  const ct = useChartTheme()
  const option = useMemo<EChartsOption>(() => {
    const sorted = [...terms].sort((a, b) => Math.abs(b.value) - Math.abs(a.value))
    return {
      tooltip: {
        trigger: 'item',
        formatter: (p: unknown) => {
          const term = sorted[(p as { dataIndex: number }).dataIndex]
          return `${humanize(term?.name ?? '')}<br/>€${(term?.value ?? 0).toFixed(2)} · ${((term?.share ?? 0) * 100).toFixed(1)}% of objective`
        },
      },
      grid: { left: 8, right: 64, top: 8, bottom: 8, containLabel: true },
      xAxis: { type: 'value', axisLabel: { fontSize: 9 }, splitLine: { lineStyle: { type: 'dashed' } } },
      yAxis: { type: 'category', data: sorted.map(t => humanize(t.name)), inverse: true, axisLabel: { fontSize: 10, width: 220, overflow: 'truncate' } },
      series: [
        {
          type: 'bar',
          data: sorted.map(t => Math.abs(t.value)),
          barMaxWidth: 14,
          itemStyle: { borderRadius: [0, 3, 3, 0], color: ct.accent },
          label: {
            show: true,
            position: 'right',
            distance: 8,
            fontSize: 9,
            color: ct.softColor,
            textBorderWidth: 0,
            formatter: (p: unknown) => {
              const v = sorted[(p as { dataIndex: number }).dataIndex]?.value ?? 0
              return `${v < 0 ? '−' : ''}€${compact(Math.abs(v))}`
            },
          },
        },
      ],
    }
  }, [terms, ct])
  return <EChartsBase option={option} height={height ?? barChartHeight(terms.length)} />
}

/* ── Constraint slack: horizontal bars coloured by status ─────────────────── */

export function ConstraintSlackChart({ rows, height }: { rows: ConstraintRow[]; height?: number }) {
  const ct = useChartTheme()
  const option = useMemo<EChartsOption>(() => ({
    tooltip: {
      trigger: 'item',
      formatter: (p: unknown) => {
        const row = rows[(p as { dataIndex: number }).dataIndex]
        return `${humanize(row?.name ?? '')}<br/>slack ${(row?.slack ?? 0).toFixed(3)} kWh · ${row?.status ?? 'unknown'}`
      },
    },
    grid: { left: 8, right: 64, top: 8, bottom: 8, containLabel: true },
    xAxis: { type: 'value', axisLabel: { fontSize: 9 }, splitLine: { lineStyle: { type: 'dashed' } } },
    yAxis: { type: 'category', data: rows.map(r => humanize(r.name)), inverse: true, axisLabel: { fontSize: 10, width: 220, overflow: 'truncate' } },
    series: [
      {
        type: 'bar',
        // binding = zero slack (danger) · active = partially used (warning) · else success
        data: rows.map(r => ({
          value: r.slack,
          itemStyle: { color: r.status === 'binding' ? ct.danger : r.status === 'active' ? ct.warning : ct.success, borderRadius: [0, 3, 3, 0] },
        })),
        barMaxWidth: 12,
        label: {
          show: true,
          position: 'right',
          distance: 8,
          fontSize: 9,
          color: ct.softColor,
          textBorderWidth: 0,
          formatter: (p: unknown) => compact((p as { value: number }).value),
        },
      },
    ],
  }), [rows, ct])
  return <EChartsBase option={option} height={height ?? barChartHeight(rows.length)} />
}

/* ── Forecast: association by hour of day for the top drivers ────────────── */

export function DriverHourlyChart({ features, hours, rows, height = 240 }: {
  features: string[]
  hours: number[]
  /** One |r| per hour for each feature, same order as `features`. */
  rows: number[][]
  height?: number
}) {
  // Line charts always go through the one time-series chart (legend with live values, hover rule, steps).
  const labels = useMemo(() => hours.map(pad), [hours])
  const series = useMemo<EnergyTimeSeriesSeries[]>(
    () =>
      features.map((feature, i) => ({
        id: feature,
        label: humanize(feature),
        unit: '|r|',
        axis: 'power',
        color: `var(--series-cat-${(i % 8) + 1})`,
        fillOpacity: 0,
        values: (rows[i] ?? []).map((v) => (Number.isFinite(v) ? v : Number.NaN)),
      })),
    [features, rows],
  )
  return (
    <EnergyTimeSeriesChart
      labels={labels}
      series={series}
      height={height}
      className="rounded-lg border-0 bg-transparent p-0"
    />
  )
}

/* ── Forecast: observed response to +1 std dev of each input ─────────────── */

export function SensitivityChart({ features, units }: { features: SensitivityFeature[]; units: string }) {
  const ct = useChartTheme()
  const option = useMemo<EChartsOption>(() => ({
    tooltip: {
      trigger: 'item',
      formatter: (p: unknown) => {
        const f = features[(p as { dataIndex: number }).dataIndex]
        if (!f) return ''
        return `${humanize(f.feature)} +1 std dev (${compact(f.std)})<br/>target ${f.effect_per_std >= 0 ? 'higher' : 'lower'} by ${formatQuantity(Math.abs(f.effect_per_std), units)}`
      },
    },
    grid: { left: 8, right: 72, top: 8, bottom: 8, containLabel: true },
    xAxis: { type: 'value', axisLabel: { fontSize: 9 }, splitLine: { lineStyle: { type: 'dashed' } } },
    yAxis: { type: 'category', data: features.map(f => humanize(f.feature)), inverse: true, axisLabel: { fontSize: 10, width: 200, overflow: 'truncate' } },
    series: [
      {
        type: 'bar',
        barMaxWidth: 14,
        data: features.map(f => ({
          value: f.effect_per_std,
          itemStyle: { color: f.effect_per_std >= 0 ? ct.accent : ct.warning, borderRadius: f.effect_per_std >= 0 ? [0, 3, 3, 0] : [3, 0, 0, 3] },
        })),
        label: {
          show: true,
          position: 'right',
          distance: 8,
          fontSize: 9,
          color: ct.softColor,
          textBorderWidth: 0,
          formatter: (p: unknown) => {
            const v = (p as { value: number }).value
            return `${v >= 0 ? '+' : '−'}${compact(Math.abs(v))}`
          },
        },
      },
    ],
  }), [features, units, ct])
  return <EChartsBase option={option} height={barChartHeight(features.length)} />
}

/* ── Forecast: mean absolute error per hour of day ───────────────────────── */

export function HourlyErrorChart({ byHour, overall, units, highlight, height = 240 }: {
  byHour: Array<{ hour: number; mae: number }>
  overall: number
  units: string
  /** Hours drawn in the warning colour (the worst ones). */
  highlight: number[]
  height?: number
}) {
  const ct = useChartTheme()
  const option = useMemo<EChartsOption>(() => ({
    tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' }, valueFormatter: (v: unknown) => formatQuantity(Number(v), units) },
    grid: { left: 8, right: 16, top: 16, bottom: 8, containLabel: true },
    xAxis: { type: 'category', data: byHour.map(h => pad(h.hour)), axisLabel: { fontSize: 9, interval: 1 } },
    yAxis: { type: 'value', axisLabel: { fontSize: 9, formatter: (v: number) => compact(v) }, splitLine: { lineStyle: { type: 'dashed' } } },
    series: [
      {
        name: 'MAE',
        type: 'bar',
        barMaxWidth: 18,
        data: byHour.map(h => ({
          value: h.mae,
          itemStyle: { color: highlight.includes(h.hour) ? ct.warning : ct.accent, borderRadius: [3, 3, 0, 0] },
        })),
        markLine: {
          symbol: 'none',
          silent: true,
          lineStyle: { type: 'dashed', color: ct.axisColor },
          label: {
            formatter: `MAE ${formatQuantity(overall, units)}`,
            fontSize: 9,
            position: 'insideEndTop',
            color: ct.softColor,
            backgroundColor: ct.surface,
            padding: [2, 4],
            borderRadius: 3,
            textBorderWidth: 0,
          },
          data: [{ yAxis: overall }],
        },
      },
    ],
  }), [byHour, overall, units, highlight, ct])
  return <EChartsBase option={option} height={height} />
}
