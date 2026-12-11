// digires-ds-escape: Experiment results charts composition with design-system tokens.
'use client'

import { memo, useMemo, useState } from 'react'
import { Activity, BarChart2, Building2 } from '@/components/ui/solar-icons'
import {
  ChartCard,
  Badge,
  EmptyState,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  ToggleGroup,
  ToggleGroupItem,
  type LegendItem,
} from '@/components/ui'
import {
  EnergyTimeSeriesChart,
  inferSamplesPerDay,
  type EnergyTimeSeriesSeries,
} from '@/components/charts/energy-time-series-chart'
import { EChartsBase } from '@/components/charts/echarts-base'
import { useChartTheme, type ChartTheme } from '@/hooks/use-chart-theme'
import { forecastSeries } from '@/components/charts/forecast-series'
import { formatNumber } from '@/lib/formatters'

/** "hourly resolution" / "15-min resolution" from samples per day. */
function resolutionLabel(samplesPerDay: number): string {
  return samplesPerDay === 24 ? 'hourly resolution' : `${Math.round(1440 / samplesPerDay)}-min resolution`
}

/**
 * Building-level `soc` arrives in two scales: the experiment runner sends a 0–1 fraction
 * (`building_soc`), the MetaLearn aggregator already sends percent. Plot both as 0–100 %.
 */
function normalizeSocSeries(data: Array<{ soc?: number | null }>): number[] {
  const isFraction =
    data.some((p) => p.soc != null && Number.isFinite(p.soc) && p.soc > 0 && p.soc <= 1) &&
    data.every((p) => p.soc == null || !Number.isFinite(p.soc) || p.soc <= 1)
  // A missing sample (MetaLearn sends `null` for NaN steps) is a gap, not an empty battery.
  return data.map((p) =>
    typeof p.soc === 'number' && Number.isFinite(p.soc) ? +(isFraction ? p.soc * 100 : p.soc).toFixed(1) : Number.NaN,
  )
}

export interface ChartPoint {
  t: string
  forecasted: number
  actual: number
  day?: number
  p10?: number
  p90?: number
}

export interface OptimizationDispatchPoint {
  t: string
  hour?: number
  demand?: number
  pv?: number
  gridImport?: number
  gridExport?: number
  batteryCharge?: number
  batteryDischarge?: number
  soc?: number
  netLoad?: number
}

interface ForecastChartProps {
  data: ChartPoint[]
  /** Full series, for the day count and resolution in the description. */
  allData: ChartPoint[]
  height?: number
  minimal?: boolean
}

interface AlgorithmResult {
  status: string
  kpis: Record<string, number | null | undefined>
  error?: string
}

interface OptimizationResultsChartProps {
  perAlgorithm: Record<string, AlgorithmResult>
  kpiIds: string[]
  /** Optional outer-card title/description: omit to suppress the inner ChartCard header. */
  title?: string
  description?: string
}

interface OptimizationDispatchChartProps {
  data: OptimizationDispatchPoint[]
}

const OPTIMIZATION_KPI_LABELS: Record<string, string> = {
  cost_saving: 'Cost saving',
  peak_reduction: 'Peak reduction',
  peak_reduction_pct: 'Peak reduction',
  self_suff: 'Self-sufficiency',
  self_sufficiency_pct: 'Self-sufficiency',
  self_consumption: 'Self-consumption',
  self_consumption_pct: 'Self-consumption',
  co2_reduction: 'CO₂ saved',
  co2_reduction_kg: 'CO₂ saved',
  grid_import: 'Grid import',
  grid_import_kwh: 'Grid import',
  grid_export: 'Grid export',
  grid_export_kwh: 'Grid export',
  pv_generation: 'PV generation',
  pv_generation_kwh: 'PV generation',
  bess_cycles: 'Battery cycles',
  bess_utilisation: 'Battery use',
  bess_utilisation_pct: 'Battery use',
}

/** Categorical KPI colours, 10 distinct hues resolved from `--status-*` tokens. */
function optimizationKpiColors(ct: ChartTheme): string[] {
  const { status } = ct
  return [
    status.green,
    status.blue,
    status.orange,
    status.violet,
    status.cyan,
    status.pink,
    status.moss,
    status.red,
    status.indigo,
    status.yellow,
  ]
}

const PCT_KPI_KEYS = new Set([
  'peak_reduction',
  'peak_reduction_pct',
  'self_suff',
  'self_sufficiency_pct',
  'self_consumption',
  'self_consumption_pct',
  'bess_utilisation',
  'bess_utilisation_pct',
])

function isPercentKpi(kpiId: string): boolean {
  return PCT_KPI_KEYS.has(kpiId) || kpiId.endsWith('_pct')
}

function kpiUnitSuffix(kpiId: string): string {
  if (isPercentKpi(kpiId)) return '%'
  if (kpiId.endsWith('_eur') || kpiId === 'cost_saving') return ' €'
  if (kpiId.endsWith('_kwh') || kpiId === 'grid_import' || kpiId === 'grid_export' || kpiId === 'pv_generation') return ' kWh'
  if (kpiId.endsWith('_kw')) return ' kW'
  if (kpiId.endsWith('_kg') || kpiId === 'co2_reduction') return ' kg'
  return ''
}

/** Tokens of a snake_case KPI key that keep a fixed spelling (units, acronyms). */
const KPI_TOKEN_CASE: Record<string, string> = {
  kw: 'kW', kwh: 'kWh', mw: 'MW', mwh: 'MWh', kg: 'kg', eur: 'EUR', co2: 'CO₂',
  pv: 'PV', bess: 'BESS', soc: 'SoC', soe: 'SoE', lec: 'LEC', mape: 'MAPE', mae: 'MAE', rmse: 'RMSE',
}

function formatKpiLabel(kpiId: string): string {
  if (OPTIMIZATION_KPI_LABELS[kpiId]) return OPTIMIZATION_KPI_LABELS[kpiId]
  const label = kpiId
    .split('_')
    .filter(Boolean)
    .map(part => KPI_TOKEN_CASE[part.toLowerCase()] ?? part.toLowerCase())
    .join(' ')
  return label.charAt(0).toUpperCase() + label.slice(1)
}

function getNumericKpiIds(
  perAlgorithm: Record<string, AlgorithmResult>,
  kpiIds: string[],
): string[] {
  const availableIds = new Set<string>()
  Object.values(perAlgorithm).forEach(result => {
    Object.entries(result.kpis ?? {}).forEach(([key, value]) => {
      if (typeof value === 'number' && Number.isFinite(value)) {
        availableIds.add(key)
      }
    })
  })

  const selectedIds = kpiIds.filter(id => availableIds.has(id))
  return selectedIds.length > 0 ? selectedIds : [...availableIds]
}

export const ForecastChart = memo(function ForecastChart({
  data,
  allData,
  height = 400,
  minimal = false,
}: ForecastChartProps) {
  const [mode, setMode] = useState<'forecast' | 'error'>('forecast')

  const actualDays = useMemo(() => new Set(allData.map((d) => d.day ?? 1)).size, [allData])
  const pointsPerDay = actualDays > 0 ? Math.round(allData.length / actualDays) : 0
  const labels = useMemo(() => data.map((d) => d.t), [data])
  const series = useMemo<EnergyTimeSeriesSeries[]>(
    () =>
      mode === 'forecast' || minimal
        ? forecastSeries({
            actual: data.map((d) => d.actual),
            forecast: data.map((d) => d.forecasted),
            lower: data.some((d) => d.p10 != null) ? data.map((d) => d.p10) : [],
            upper: data.some((d) => d.p90 != null) ? data.map((d) => d.p90) : [],
            forecastLabel: 'Forecasted',
          })
        : [{ id: 'error', label: 'Forecast − actual', unit: 'kW', axis: 'power', color: 'var(--series-cat-3)', values: data.map((d) => d.forecasted - d.actual) }],
    [data, minimal, mode],
  )

  const chart = (
    <EnergyTimeSeriesChart
      labels={labels}
      series={series}
      samplesPerDay={inferSamplesPerDay(labels)}
      className="h-full min-h-0 flex-1 rounded-lg border-0 bg-transparent p-0"
    />
  )

  if (minimal) {
    return (
      <div style={{ height }} className="flex w-full">
        {data.length === 0 ? (
          <EmptyState variant="dashed" size="compact" className="h-full min-h-0 w-full" title="No data for this selection" />
        ) : (
          chart
        )}
      </div>
    )
  }

  const resolution = pointsPerDay <= 24
    ? `${actualDays}-day validation · 1 h resolution`
    : `${actualDays}-day validation · ${Math.round(1440 / Math.max(pointsPerDay, 1))}-min resolution`

  return (
    <ChartCard
      title="Forecast vs actual"
      description={mode === 'forecast' ? `${resolution} · dashed line is the model forecast` : `${resolution} · forecast error per step (above zero = over-forecast)`}
      actions={
        <ToggleGroup
          type="single"
          size="sm"
          value={mode}
          onValueChange={(v) => v && setMode(v as 'forecast' | 'error')}
          aria-label="Chart series"
        >
          <ToggleGroupItem value="forecast">
            <Activity aria-hidden="true" />
            Forecast
          </ToggleGroupItem>
          <ToggleGroupItem value="error">
            <BarChart2 aria-hidden="true" />
            Error
          </ToggleGroupItem>
        </ToggleGroup>
      }
      height={height}
      empty={data.length === 0 ? 'No data for this selection' : false}
    >
      {chart}
    </ChartCard>
  )
})
export const OptimizationResultsChart = memo(function OptimizationResultsChart({
  perAlgorithm,
  kpiIds,
  title,
  description,
}: OptimizationResultsChartProps) {
  const chartTheme = useChartTheme()

  const algorithms = useMemo(() => Object.keys(perAlgorithm), [perAlgorithm])
  const numericKpiIds = useMemo(
    () => getNumericKpiIds(perAlgorithm, kpiIds),
    [perAlgorithm, kpiIds],
  )

  const hasChartData = algorithms.length > 0 && numericKpiIds.length > 0
  const statusCounts = useMemo(() => {
    return algorithms.reduce<Record<string, number>>((acc, algorithmId) => {
      const status = perAlgorithm[algorithmId]?.status ?? 'unknown'
      return { ...acc, [status]: (acc[status] ?? 0) + 1 }
    }, {})
  }, [algorithms, perAlgorithm])

  const colors = useMemo(() => optimizationKpiColors(chartTheme), [chartTheme])
  const legend = useMemo<LegendItem[]>(
    () => numericKpiIds.map((kpiId, i) => ({ label: formatKpiLabel(kpiId), color: colors[i % colors.length], shape: 'square' })),
    [colors, numericKpiIds],
  )

  const hasPct = useMemo(() => numericKpiIds.some(isPercentKpi), [numericKpiIds])
  const hasNonPct = useMemo(() => numericKpiIds.some((id) => !isPercentKpi(id)), [numericKpiIds])
  const splitAxes = hasPct && hasNonPct
  // Percent KPIs can leave 0–100 (a negative peak reduction when the run raises the peak): widen the axis to fit them.
  const pctAxisBounds = useMemo(() => {
    const values = numericKpiIds
      .filter(isPercentKpi)
      .flatMap((kpiId) => algorithms.map((algorithmId) => perAlgorithm[algorithmId]?.kpis?.[kpiId]))
      .filter((value): value is number => typeof value === 'number' && Number.isFinite(value))
    return { min: Math.floor(Math.min(0, ...values)), max: Math.ceil(Math.max(100, ...values)) }
  }, [algorithms, numericKpiIds, perAlgorithm])

  const option = useMemo(() => ({
    color: colors,
    tooltip: {
      trigger: 'axis' as const,
      // The chart host clips overflow: keep the tooltip inside the plot.
      confine: true,
      axisPointer: { type: 'shadow' as const },
      valueFormatter: (value: unknown) => (typeof value === 'number' ? formatNumber(Math.round(value * 100) / 100) : 'n/a'),
    },
    grid: { left: 8, right: splitAxes ? 12 : 8, top: 18, bottom: 8, containLabel: true },
    xAxis: {
      type: 'category' as const,
      data: algorithms,
      axisLabel: { interval: 0, margin: 10 },
    },
    yAxis: splitAxes
      ? [
          {
            type: 'value' as const,
            axisLabel: { formatter: (v: number) => formatNumber(v), margin: 8 },
          },
          {
            type: 'value' as const,
            min: pctAxisBounds.min,
            max: pctAxisBounds.max,
            position: 'right' as const,
            axisLabel: { formatter: (v: number) => `${formatNumber(v)}%`, margin: 8 },
            splitLine: { show: false },
          },
        ]
      : {
          type: 'value' as const,
          axisLabel: {
            formatter: (v: number) => (hasPct ? `${formatNumber(v)}%` : formatNumber(v)),
            margin: 8,
          },
        },
    series: numericKpiIds.map((kpiId) => {
      const unit = kpiUnitSuffix(kpiId)
      return {
        name: formatKpiLabel(kpiId),
        type: 'bar' as const,
        ...(splitAxes ? { yAxisIndex: isPercentKpi(kpiId) ? 1 : 0 } : {}),
        tooltip: unit
          ? {
              valueFormatter: (value: unknown) =>
                typeof value === 'number' ? `${formatNumber(Math.round(value * 100) / 100)}${unit}` : 'n/a',
            }
          : undefined,
        data: algorithms.map(algorithmId => {
          const value = perAlgorithm[algorithmId]?.kpis?.[kpiId]
          return typeof value === 'number' && Number.isFinite(value) ? value : null
        }),
        barMaxWidth: 28,
      }
    }),
  }), [algorithms, colors, hasPct, numericKpiIds, pctAxisBounds, perAlgorithm, splitAxes])

  const toolbar = (
    <div className="flex shrink-0 flex-wrap justify-end gap-1.5">
      {Object.entries(statusCounts).map(([status, count]) => (
        <Badge key={status} variant={status === 'error' ? 'danger' : 'neutral'} size="sm">
          {count} {status}
        </Badge>
      ))}
    </div>
  )
  return (
    <ChartCard
      title={title ?? 'Optimisation KPI comparison'}
      description={description ?? 'KPI values by solver — unavailable algorithms remain visible in the run evidence'}
      actions={toolbar}
      legend={legend}
      height={280}
      empty={hasChartData ? false : 'No numeric optimisation KPIs were returned for charting.'}
    >
      <EChartsBase option={option} height="100%" />
    </ChartCard>
  )
})


export const OptimizationDispatchChart = memo(function OptimizationDispatchChart({
  data,
}: OptimizationDispatchChartProps) {
  // 8 760 = full year at hourly resolution
  const visibleData = useMemo(() => data.slice(0, Math.min(data.length, 8760)), [data])

  const labels = useMemo(() => visibleData.map((point) => point.t), [visibleData])

  const series = useMemo<EnergyTimeSeriesSeries[]>(() => {
    return [
      {
        id: 'pv',
        label: 'PV generation',
        unit: 'kW',
        axis: 'power',
        color: 'var(--series-pv)',
        values: visibleData.map((p) => p.pv ?? 0),
      },
      {
        id: 'load',
        label: 'Base load',
        unit: 'kW',
        axis: 'power',
        color: 'var(--series-load)',
        values: visibleData.map((p) => p.demand ?? 0),
      },
      {
        // Net grid power: + import, − export.
        id: 'grid',
        label: 'Grid',
        unit: 'kW',
        axis: 'power',
        color: 'var(--series-grid)',
        values: visibleData.map((p) => (p.gridImport ?? 0) - (p.gridExport ?? 0)),
      },
      {
        // Net battery power: + charging, − discharging.
        id: 'battery',
        label: 'Battery',
        unit: 'kW',
        axis: 'power',
        color: 'var(--series-battery)',
        values: visibleData.map((p) => (p.batteryCharge ?? 0) - (p.batteryDischarge ?? 0)),
      },
      {
        // Engine chart rows carry `soc` from the runner's `soc_kwh`: stored energy, not a percentage.
        id: 'soe',
        label: 'SoE',
        unit: 'kWh',
        axis: 'state',
        color: 'var(--series-soc)',
        values: visibleData.map((p) => (typeof p.soc === 'number' && Number.isFinite(p.soc) ? p.soc : Number.NaN)),
      },
    ]
  }, [visibleData])

  const toolbar = (
    <Badge variant="neutral" size="sm" icon={<Activity className="size-3" aria-hidden="true" />}>
      kW / kWh
    </Badge>
  )

  const description = `${visibleData.length.toLocaleString()} points · hourly resolution`

  return (
    <ChartCard
      title="Engine dispatch result"
      description={description}
      actions={toolbar}
      height={360}
      className="rounded-token-lg"
    >
      {visibleData.length > 0 ? (
        <EnergyTimeSeriesChart
          labels={labels}
          series={series}
          height="100%"
          samplesPerDay={inferSamplesPerDay(labels)}
          className="h-full min-h-0 flex-1 rounded-token-lg border-0 bg-transparent p-0"
        />
      ) : (
        <EmptyState variant="dashed" className="h-72" title="No dispatch data available" />
      )}
    </ChartCard>
  )
})

export interface AggregatorDispatchPoint {
  t: string
  timeStep?: number
  substationImport?: number
  substationExport?: number
  netLoad?: number
  wholesalePrice?: number
  retailTariffImp?: number
  retailTariffExp?: number
}

export interface AggregatorSubstationChartProps {
  data: AggregatorDispatchPoint[]
}

export const AggregatorSubstationChart = memo(function AggregatorSubstationChart({
  data,
}: AggregatorSubstationChartProps) {
  const visibleData = useMemo(() => data.slice(0, Math.min(data.length, 8760)), [data])
  const labels = useMemo(
    () => visibleData.map((p, i) => p.t || (typeof p.timeStep === 'number' ? `t${p.timeStep}` : `h${i}`)),
    [visibleData],
  )

  const series = useMemo<EnergyTimeSeriesSeries[]>(() => {
    return [
      {
        // Net substation exchange (+ import, − export). The backends send `netLoad` as exactly that, so it
        // is one line, not two overlapping ones; import − export is the fallback when `netLoad` is missing.
        id: 'substation',
        label: 'Substation',
        unit: 'kW',
        axis: 'power',
        color: 'var(--series-cat-1)',
        values: visibleData.map((p) =>
          typeof p.netLoad === 'number' && Number.isFinite(p.netLoad)
            ? p.netLoad
            : (p.substationImport ?? 0) - (p.substationExport ?? 0),
        ),
      },
      {
        id: 'wholesale-price',
        label: 'Wholesale price',
        unit: 'EUR/kWh',
        axis: 'state',
        color: 'var(--series-cat-9)',
        values: visibleData.map((p) => p.wholesalePrice ?? 0),
      },
      {
        id: 'retail-tariff-imp',
        label: 'Retail tariff (imp)',
        unit: 'EUR/kWh',
        axis: 'state',
        color: 'var(--series-cat-6)',
        values: visibleData.map((p) => p.retailTariffImp ?? 0),
      },
      {
        id: 'retail-tariff-exp',
        label: 'Retail tariff (exp)',
        unit: 'EUR/kWh',
        axis: 'state',
        color: 'var(--series-cat-5)',
        dashed: true,
        values: visibleData.map((p) => p.retailTariffExp ?? 0),
      },
    ]
  }, [visibleData])

  const toolbar = (
    <div className="flex items-center gap-1.5">
      <Badge variant="neutral" size="sm">Aggregator level</Badge>
      <Badge variant="neutral" size="sm" icon={<Activity className="size-3" aria-hidden="true" />}>
        kW · EUR/kWh
      </Badge>
    </div>
  )

  return (
    <ChartCard
      title="Aggregator substation & market dispatch"
      description={`${visibleData.length.toLocaleString()} points · wholesale arbitrage & peak congestion management`}
      actions={toolbar}
      height={360}
      className="rounded-token-lg"
    >
      {visibleData.length > 0 ? (
        <EnergyTimeSeriesChart
          labels={labels}
          series={series}
          height="100%"
          samplesPerDay={inferSamplesPerDay(labels)}
          className="h-full min-h-0 flex-1 rounded-token-lg border-0 bg-transparent p-0"
        />
      ) : (
        <EmptyState variant="dashed" className="h-72" title="No aggregator substation data available" />
      )}
    </ChartCard>
  )
})

export interface BuildingDispatchPoint {
  t: string
  timeStep?: number
  demand?: number
  pv?: number
  batteryCharge?: number
  batteryDischarge?: number
  soc?: number
  soe?: number
  gridImport?: number
  gridExport?: number
  netLoad?: number
}

/** PV, base load, net grid and net battery power of a dispatch, in kW on one axis. Shared by the result page and Home. */
export function dispatchPowerSeries(points: BuildingDispatchPoint[]): EnergyTimeSeriesSeries[] {
  const power = { unit: 'kW', axis: 'power' as const }
  return [
    { ...power, id: 'pv', label: 'PV generation', color: 'var(--series-pv)', values: points.map((p) => p.pv ?? 0) },
    { ...power, id: 'load', label: 'Base load', color: 'var(--series-load)', values: points.map((p) => p.demand ?? 0) },
    // Net grid power: + import, − export.
    { ...power, id: 'grid', label: 'Grid', color: 'var(--series-grid)', values: points.map((p) => (p.gridImport ?? 0) - (p.gridExport ?? 0)) },
    // Net battery power: + charging, − discharging.
    {
      ...power,
      id: 'battery',
      label: 'Battery',
      color: 'var(--series-battery)',
      values: points.map((p) => (p.batteryCharge ?? 0) - (p.batteryDischarge ?? 0)),
    },
  ]
}

export interface BuildingDispatchChartProps {
  buildingData: Record<string, BuildingDispatchPoint[]>
  buildingNames?: string[]
}

const EMPTY_BUILDING_NAMES: string[] = []

export const BuildingDispatchChart = memo(function BuildingDispatchChart({
  buildingData,
  buildingNames = EMPTY_BUILDING_NAMES,
}: BuildingDispatchChartProps) {
  const names = useMemo(() => {
    if (buildingNames.length > 0) return buildingNames
    return Object.keys(buildingData)
  }, [buildingNames, buildingData])

  const [selectedBuilding, setSelectedBuilding] = useState<string>(() => names[0] ?? '')

  const currentBuilding = names.includes(selectedBuilding) ? selectedBuilding : (names[0] ?? '')
  const data = useMemo(() => buildingData[currentBuilding] ?? [], [buildingData, currentBuilding])
  const visibleData = useMemo(() => data.slice(0, Math.min(data.length, 8760)), [data])

  const labels = useMemo(
    () => visibleData.map((p, i) => p.t || (typeof p.timeStep === 'number' ? `t${p.timeStep}` : `h${i}`)),
    [visibleData],
  )

  const series = useMemo<EnergyTimeSeriesSeries[]>(() => {
    // Not every source sends battery state (the MetaLearn aggregator has no `soe`);
    // leave a missing field out instead of drawing a fake line at 0.
    const has = (field: 'soc' | 'soe') => visibleData.some((p) => typeof p[field] === 'number' && Number.isFinite(p[field]))
    const all: EnergyTimeSeriesSeries[] = [
      ...dispatchPowerSeries(visibleData),
      {
        id: 'soc',
        label: 'SoC',
        unit: '%',
        axis: 'state',
        color: 'var(--series-soc)',
        values: normalizeSocSeries(visibleData),
      },
      {
        id: 'soe',
        label: 'SoE',
        unit: 'kWh',
        axis: 'state',
        color: 'var(--series-cat-8)',
        dashed: true,
        values: visibleData.map((p) => (typeof p.soe === 'number' && Number.isFinite(p.soe) ? p.soe : Number.NaN)),
      },
    ]
    return all.filter((item) => (item.id === 'soc' || item.id === 'soe' ? has(item.id) : true))
  }, [visibleData])

  const samplesPerDay = inferSamplesPerDay(labels)
  const description = `PV, battery and net grid power per building · ${formatNumber(visibleData.length)} points${samplesPerDay ? ` · ${resolutionLabel(samplesPerDay)}` : ''}`

  const buildingSelect = names.length > 0 ? (
    <Select value={currentBuilding} onValueChange={setSelectedBuilding}>
      <SelectTrigger
        aria-label="Select building"
        className="w-auto min-w-44 max-w-72 justify-start gap-2 text-xs [&>svg:last-child]:ml-auto"
      >
        <Building2 className="size-3.5 shrink-0 text-(--text-muted)" aria-hidden="true" />
        <SelectValue placeholder="Select building" />
      </SelectTrigger>
      <SelectContent align="end">
        {names.map((name) => (
          <SelectItem key={name} value={name} className="text-xs">
            {name}
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  ) : undefined

  return (
    <ChartCard
      title="Building dispatch"
      description={description}
      actions={buildingSelect}
      height={360}
      empty={visibleData.length > 0 ? false : 'No building dispatch data available'}
    >
      <EnergyTimeSeriesChart
        labels={labels}
        series={series}
        height="100%"
        samplesPerDay={samplesPerDay}
        className="h-full min-h-0 flex-1 rounded-token-lg border-0 bg-transparent p-0"
      />
    </ChartCard>
  )
})
