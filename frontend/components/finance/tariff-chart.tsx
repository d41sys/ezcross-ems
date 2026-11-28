'use client'

import { useEffect, useMemo, useState } from 'react'
import type { EChartsOption } from 'echarts'

import { EChartsBase } from '@/components/charts/echarts-base'
import { EnergyTimeSeriesChart, type EnergyTimeSeriesSeries } from '@/components/charts/energy-time-series-chart'
import { ChartCard, ToggleGroup, ToggleGroupItem, type LegendItem } from '@/components/ui'
import { useChartTheme } from '@/hooks/use-chart-theme'
import { buildApiUrl, getPublicApiBaseUrl } from '@/lib/api-url'

const API_BASE = getPublicApiBaseUrl()

/** A `--series-*` token's value: ECharts paints on canvas and cannot read CSS variables. */
function seriesTokenColor(token: string): string | undefined {
  if (typeof document === 'undefined') return undefined
  return getComputedStyle(document.documentElement).getPropertyValue(token).trim() || undefined
}
const CHART_HEIGHT = 240

// ─── Backend response shape ───────────────────────────────────────────────────

interface DailyPreview {
  hours: number[]
  import_prices: number[]
  export_price: number
  peak_hours: number[]
  shoulder_hours: number[]
  offpeak_hours: number[]
  currency: string
  country: string
}

// ─── Chart data ───────────────────────────────────────────────────────────────

type Zone = 'offpeak' | 'shoulder' | 'peak'

interface ChartPoint {
  hour: number
  import: number
  zone: Zone
}

interface TariffData {
  points: ChartPoint[]
  exportPrice: number
  currency: string
}

/** Hourly = the 24 h step curve; Bands = mean import price per time-of-use band. */
export type TariffView = 'hourly' | 'bands'

const ZONES: readonly { zone: Zone; label: string }[] = [
  { zone: 'offpeak', label: 'Off-peak' },
  { zone: 'shoulder', label: 'Shoulder' },
  { zone: 'peak', label: 'Peak' },
]

const VIEW_DESCRIPTION: Record<TariffView, string> = {
  hourly: '24-hour import price with flat export feed-in',
  bands: 'Mean import price per time-of-use band',
}

// ─── Props ────────────────────────────────────────────────────────────────────

export interface TariffChartProps {
  country: string
  /** Initial view; the ToggleGroup owns it afterwards. */
  defaultView?: TariffView
  className?: string
}

// ─── Component ────────────────────────────────────────────────────────────────

export function TariffChart({ country, defaultView = 'hourly', className }: TariffChartProps) {
  const [data, setData] = useState<TariffData | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [view, setView] = useState<TariffView>(defaultView)
  const ct = useChartTheme()

  useEffect(() => {
    if (!country) return

    let cancelled = false
    setLoading(true)
    setError(null)

    const fetchPreview = async () => {
      try {
        const sessionRes = await fetch('/api/auth/session')
        const session = (await sessionRes.json()) as { user?: { accessToken?: string } }
        const token = session?.user?.accessToken ?? ''

        const res = await fetch(
          buildApiUrl(`/tariffs/${encodeURIComponent(country)}/preview`, API_BASE),
          { headers: token ? { Authorization: `Bearer ${token}` } : {} },
        )
        if (!res.ok) throw new Error(`HTTP ${res.status}`)

        const preview = (await res.json()) as DailyPreview
        if (cancelled) return

        const peak = new Set(preview.peak_hours)
        const shoulder = new Set(preview.shoulder_hours)
        setData({
          currency: preview.currency,
          exportPrice: preview.export_price,
          points: preview.hours.map((hour, i) => ({
            hour,
            import: preview.import_prices[i] ?? 0,
            zone: peak.has(hour) ? 'peak' : shoulder.has(hour) ? 'shoulder' : 'offpeak',
          })),
        })
      } catch (err) {
        if (!cancelled) setError(err instanceof Error ? err.message : 'Failed to load tariff data')
      } finally {
        if (!cancelled) setLoading(false)
      }
    }

    void fetchPreview()
    return () => {
      cancelled = true
    }
  }, [country])

  const currency = data?.currency ?? 'EUR'
  const unit = `${currency}/kWh`

  const hourly = useMemo(() => {
    if (!data || data.points.length === 0) return null
    return {
      labels: data.points.map((p) => `${String(p.hour).padStart(2, '0')}:00`),
      series: [
        { id: 'import', label: 'Import', unit, axis: 'power', color: 'var(--series-cat-1)', values: data.points.map((p) => p.import) },
        {
          id: 'export',
          label: 'Export',
          unit,
          axis: 'power',
          color: 'var(--series-cat-2)',
          dashed: true,
          fillOpacity: 0,
          values: data.points.map(() => data.exportPrice),
        },
      ] satisfies EnergyTimeSeriesSeries[],
    }
  }, [data, unit])

  // Bands: mean import price per time-of-use band against the flat export feed-in (categories, not a time series).
  const bandsOption = useMemo<EChartsOption | null>(() => {
    if (!data || data.points.length === 0) return null
    const bands = ZONES.map(({ zone, label }) => {
      const prices = data.points.filter((p) => p.zone === zone).map((p) => p.import)
      return { label, mean: prices.length ? prices.reduce((a, b) => a + b, 0) / prices.length : null }
    }).filter((b): b is { label: string; mean: number } => b.mean !== null)

    // Same series tokens as the hourly chart; canvas needs them resolved (ct changes with the theme).
    const importColor = seriesTokenColor('--series-cat-1')
    const exportColor = seriesTokenColor('--series-cat-2')
    return {
      grid: { top: 12, right: 12, bottom: 4, left: 4, containLabel: true },
      xAxis: {
        type: 'category',
        data: bands.map((b) => b.label),
        axisLabel: { color: ct.axisColor, fontSize: 10, interval: 0 },
        axisLine: { lineStyle: { color: ct.borderColor } },
        axisTick: { show: false },
      },
      yAxis: {
        type: 'value',
        axisLabel: { color: ct.axisColor, fontSize: 10, formatter: (v: number) => v.toFixed(2) },
        splitLine: { lineStyle: { color: ct.gridColor, type: 'dashed' } },
      },
      tooltip: {
        trigger: 'axis',
        backgroundColor: ct.tooltipBg,
        borderColor: ct.tooltipBorder,
        textStyle: { color: ct.tooltipText, fontSize: 11 },
        valueFormatter: (v) => `${Number(v ?? 0).toFixed(3)} ${unit}`,
      },
      legend: { show: false },
      series: [
        {
          name: 'Import',
          type: 'bar',
          data: bands.map((b) => Number(b.mean.toFixed(3))),
          barMaxWidth: 40,
          itemStyle: { color: importColor, borderRadius: [4, 4, 0, 0] },
        },
        {
          name: 'Export',
          type: 'line',
          data: bands.map(() => data.exportPrice),
          lineStyle: { color: exportColor, width: 1.5, type: 'dashed' },
          itemStyle: { color: exportColor },
          symbol: 'none',
        },
      ],
    }
  }, [data, ct, unit])

  const legendItems: LegendItem[] = [
    { label: `Import (${unit})`, color: '--series-cat-1', shape: 'square' },
    { label: `Export (${unit})`, color: '--series-cat-2', shape: 'dashed' },
  ]

  return (
    <ChartCard
      className={className}
      title={`${country} tariff preview`}
      description={VIEW_DESCRIPTION[view]}
      actions={
        <ToggleGroup
          type="single"
          size="sm"
          value={view}
          onValueChange={(v) => v && setView(v as TariffView)}
          aria-label="Tariff view"
        >
          <ToggleGroupItem value="hourly">Hourly</ToggleGroupItem>
          <ToggleGroupItem value="bands">Bands</ToggleGroupItem>
        </ToggleGroup>
      }
      legend={view === 'bands' ? legendItems : undefined}
      height={CHART_HEIGHT}
      loading={loading}
      error={error}
      empty={!hourly ? `No import prices are configured for ${country}.` : false}
    >
      <figure aria-label={`${country} tariff price preview`} className="h-full">
        {view === 'hourly' && hourly ? (
          <EnergyTimeSeriesChart labels={hourly.labels} series={hourly.series} className="h-full min-h-0 flex-1 rounded-token-lg border-0 bg-transparent p-0" />
        ) : bandsOption ? (
          <EChartsBase option={bandsOption} height="100%" />
        ) : null}
      </figure>
    </ChartCard>
  )
}
