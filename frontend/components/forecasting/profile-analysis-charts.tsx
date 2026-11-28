'use client'

import { useMemo } from 'react'
import type { EChartsOption } from 'echarts'
import { EChartsBase } from '@/components/charts/echarts-base'
import { EnergyTimeSeriesChart, type EnergyTimeSeriesSeries } from '@/components/charts/energy-time-series-chart'
import { sequentialRamp, useChartTheme } from '@/hooks/use-chart-theme'
import { formatNumber } from '@/lib/formatters'
import type { EDAAnalysis } from '@/lib/api/forecast-tasks'

const compact = (v: number) => formatNumber(v, Math.abs(v) >= 100 ? 0 : Math.abs(v) >= 1 ? 1 : 2)
const hourLabel = (hour: number) => `${String(hour).padStart(2, '0')}:00`
const WEEKDAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']
const nan = (v: number | null) => v ?? Number.NaN

/** Average day: weekday and weekend mean per hour, with the P10–P90 spread of all days as a band. */
export function HourlyProfileChart({ rows, unit }: { rows: EDAAnalysis['hourly_profile']; unit: string }) {
  const series = useMemo<EnergyTimeSeriesSeries[]>(() => [
    { id: 'spread', label: 'P10–P90', unit, axis: 'power', color: 'var(--series-cat-1)', fillOpacity: 0.14, lower: rows.map((r) => nan(r.p10)), values: rows.map((r) => nan(r.p90)) },
    { id: 'weekday', label: 'Weekday mean', unit, axis: 'power', color: 'var(--series-cat-1)', fillOpacity: 0, values: rows.map((r) => nan(r.weekday_mean)) },
    { id: 'weekend', label: 'Weekend mean', unit, axis: 'power', color: 'var(--series-cat-2)', fillOpacity: 0, dashed: true, values: rows.map((r) => nan(r.weekend_mean)) },
  ], [rows, unit])
  return (
    <EnergyTimeSeriesChart
      labels={rows.map((r) => hourLabel(r.hour))}
      series={series}
      height={240}
      className="rounded-none border-0 bg-transparent p-0"
    />
  )
}

/** Value distribution: row count per bin, with the median marked. */
export function HistogramChart({ histogram, median, unit }: { histogram: EDAAnalysis['histogram']; median: number; unit: string }) {
  const ct = useChartTheme()
  const option = useMemo<EChartsOption>(() => {
    const { edges, counts } = histogram
    const labels = counts.map((_, i) => `${compact(edges[i])} – ${compact(edges[i + 1])}`)
    const medianBin = counts.findIndex((_, i) => median >= edges[i] && median <= edges[i + 1])
    return {
      tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' }, valueFormatter: (v: unknown) => `${formatNumber(Number(v))} rows` },
      grid: { left: 8, right: 12, top: 16, bottom: 8, containLabel: true },
      xAxis: {
        type: 'category',
        data: labels,
        name: unit,
        nameLocation: 'end',
        nameTextStyle: { fontSize: 9, color: ct.axisColor },
        axisLabel: { fontSize: 9, interval: Math.max(0, Math.ceil(counts.length / 6) - 1), formatter: (v: string) => v.split(' – ')[0] },
      },
      yAxis: { type: 'value', axisLabel: { fontSize: 9, formatter: (v: number) => compact(v) }, splitLine: { lineStyle: { type: 'dashed', color: ct.gridColor } } },
      series: [
        {
          name: 'Rows',
          type: 'bar',
          barCategoryGap: '12%',
          data: counts.map((count, i) => ({
            value: count,
            itemStyle: { color: i === medianBin ? ct.accentText : ct.accent, opacity: i === medianBin ? 1 : 0.55, borderRadius: [3, 3, 0, 0] },
          })),
        },
      ],
    }
  }, [histogram, median, unit, ct])
  return <EChartsBase option={option} height={200} />
}

/** Autocorrelation by lag: tall bars at 24 h and 168 h mean a daily and a weekly cycle. */
export function AcfChart({ acf }: { acf: EDAAnalysis['acf'] }) {
  const ct = useChartTheme()
  const option = useMemo<EChartsOption>(() => {
    const marked = (lag: number) => Math.abs(lag - 24) < 0.01 || Math.abs(lag - 168) < 0.01
    return {
      tooltip: {
        trigger: 'axis',
        axisPointer: { type: 'shadow' },
        valueFormatter: (v: unknown) => Number(v).toFixed(2),
      },
      grid: { left: 8, right: 12, top: 16, bottom: 8, containLabel: true },
      xAxis: {
        type: 'category',
        data: acf.map((p) => `${formatNumber(p.lag_hours, p.lag_hours % 1 === 0 ? 0 : 1)} h`),
        axisLabel: { fontSize: 9, interval: (index: number) => acf[index] != null && acf[index].lag_hours % 24 === 0 },
      },
      yAxis: {
        type: 'value',
        min: -1,
        max: 1,
        interval: 0.5,
        axisLabel: { fontSize: 9 },
        splitLine: { lineStyle: { type: 'dashed', color: ct.gridColor } },
      },
      series: [
        {
          name: 'Autocorrelation',
          type: 'bar',
          barCategoryGap: '20%',
          data: acf.map((p) => ({
            value: Number(p.value.toFixed(3)),
            itemStyle: { color: marked(p.lag_hours) ? ct.accentText : ct.accent, opacity: marked(p.lag_hours) ? 1 : 0.45 },
          })),
        },
      ],
    }
  }, [acf, ct])
  return <EChartsBase option={option} height={200} />
}

/** Mean by weekday × hour: the weekly rhythm (office hours, weekends) at a glance. */
export function WeeklyHeatmap({ cells, unit }: { cells: EDAAnalysis['weekly_heatmap']; unit: string }) {
  const ct = useChartTheme()
  const option = useMemo<EChartsOption>(() => {
    const values = cells.map((c) => c.mean).filter((v): v is number => v != null)
    const min = values.length ? Math.min(...values) : 0
    const max = values.length ? Math.max(...values) : 1
    return {
      tooltip: {
        position: 'top',
        formatter: (p: unknown) => {
          const data = p && typeof p === 'object' && 'data' in p && Array.isArray(p.data) ? p.data : []
          const [h, d, v] = data
          if (typeof h !== 'number' || typeof d !== 'number') return ''
          return `${WEEKDAYS[d]} ${hourLabel(h)}<br/><b>${typeof v === 'number' ? compact(v) : '—'}</b> ${unit}`
        },
      },
      grid: { left: 8, right: 8, top: 8, bottom: 56, containLabel: true },
      xAxis: { type: 'category', data: Array.from({ length: 24 }, (_, h) => `${h}h`), splitArea: { show: true }, axisLabel: { fontSize: 9, interval: 2 } },
      yAxis: { type: 'category', data: WEEKDAYS, inverse: true, splitArea: { show: true }, axisLabel: { fontSize: 10 } },
      visualMap: {
        min,
        max: max > min ? max : min + 1,
        calculable: true,
        orient: 'horizontal',
        left: 'center',
        bottom: 0,
        itemWidth: 10,
        itemHeight: 160,
        textStyle: { fontSize: 9 },
        formatter: (v: unknown) => compact(Number(v)),
        inRange: { color: sequentialRamp(ct, 5) },
      },
      series: [
        {
          name: `Mean ${unit}`,
          type: 'heatmap',
          data: cells.map((c) => [c.hour, c.weekday, c.mean == null ? null : Number(c.mean.toFixed(3))]),
          emphasis: { itemStyle: { borderColor: ct.tooltipText, borderWidth: 1 } },
        },
      ],
    }
  }, [cells, unit, ct])
  return <EChartsBase option={option} height={260} />
}
