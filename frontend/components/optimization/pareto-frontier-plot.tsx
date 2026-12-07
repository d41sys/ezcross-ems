'use client'

import { useMemo } from 'react'
import type { EChartsOption, TooltipComponentFormatterCallbackParams } from 'echarts'
import { EChartsBase } from '@/components/charts/echarts-base'
import { ChartCard } from '@/components/ui'
import { useChartTheme } from '@/hooks/use-chart-theme'

export interface ParetoPoint {
  algorithm: string
  cost_eur: number
  runtime_s: number
  emissions_kg?: number
  is_dominated: boolean
  metrics?: Record<string, number>
}

type ParetoMetric = 'cost_eur' | 'runtime_s' | 'emissions_kg'

interface ParetoFrontierPlotProps {
  points: ParetoPoint[]
  xMetric?: ParetoMetric
  yMetric?: ParetoMetric
  title?: string
  height?: number
}

const METRIC_LABELS: Record<ParetoMetric, string> = {
  cost_eur: 'Cost (EUR)',
  runtime_s: 'Runtime (seconds)',
  emissions_kg: 'Emissions (kg CO₂)',
}

function getFiniteCoord(point: ParetoPoint, metric: ParetoMetric): number | null {
  let raw: number | undefined
  switch (metric) {
    case 'cost_eur':
      raw = point.cost_eur
      break
    case 'runtime_s':
      raw = point.runtime_s
      break
    case 'emissions_kg':
      raw = point.emissions_kg ?? 0
      break
  }
  return typeof raw === 'number' && Number.isFinite(raw) ? raw : null
}

function isFinitePair(value: unknown): value is [number, number] {
  return (
    Array.isArray(value) &&
    value.length >= 2 &&
    typeof value[0] === 'number' &&
    typeof value[1] === 'number' &&
    Number.isFinite(value[0]) &&
    Number.isFinite(value[1])
  )
}

function extractParetoTooltipData(
  params: TooltipComponentFormatterCallbackParams,
): { algorithm: string; coords: [number, number]; status: 'optimal' | 'dominated' | null } | null {
  const item = Array.isArray(params) ? params[0] : params
  if (!item) return null

  const rawData = item.data
  let algorithm = 'Unknown'
  let status: 'optimal' | 'dominated' | null = null
  let coords: [number, number] | null = null

  if (typeof rawData === 'object' && rawData !== null && !Array.isArray(rawData)) {
    if ('algorithm' in rawData && typeof rawData.algorithm === 'string' && rawData.algorithm.length > 0) {
      algorithm = rawData.algorithm
    }
    if ('status' in rawData && (rawData.status === 'optimal' || rawData.status === 'dominated')) {
      status = rawData.status
    }
    if ('value' in rawData && isFinitePair(rawData.value)) {
      coords = rawData.value
    }
  }

  if (coords === null && isFinitePair(item.value)) {
    coords = item.value
  }

  if (coords === null) return null
  return { algorithm, coords, status }
}

export function ParetoFrontierPlot({
  points,
  xMetric = 'runtime_s',
  yMetric = 'cost_eur',
  title = 'Pareto frontier',
  height = 400,
}: ParetoFrontierPlotProps) {
  const ct = useChartTheme()

  const validPoints = useMemo(
    () =>
      points.filter(
        (point) =>
          getFiniteCoord(point, xMetric) !== null && getFiniteCoord(point, yMetric) !== null,
      ),
    [points, xMetric, yMetric],
  )

  const option: EChartsOption = useMemo(() => {
    const optimalColor = ct.success
    const dominatedColor = ct.status.gray
    const paretoPoints = validPoints.filter((p) => !p.is_dominated)
    const dominatedPoints = validPoints.filter((p) => p.is_dominated)

    const coord = (point: ParetoPoint, metric: ParetoMetric): number =>
      getFiniteCoord(point, metric) ?? 0

    // Draw Pareto frontier line connecting optimal points (sorted by x)
    const sortedPareto = [...paretoPoints].sort(
      (a, b) => coord(a, xMetric) - coord(b, xMetric),
    )

    const series: NonNullable<EChartsOption['series']> = [
      // Pareto frontier line
      ...(sortedPareto.length > 1
        ? [
            {
              name: 'Pareto frontier',
              type: 'line' as const,
              data: sortedPareto.map((p) => [coord(p, xMetric), coord(p, yMetric)]),
              smooth: false,
              symbol: 'none',
              lineStyle: {
                width: 2,
                color: optimalColor,
                type: 'dashed' as const,
              },
              z: 5,
            },
          ]
        : []),
      // Non-dominated points
      {
        name: 'Pareto optimal',
        type: 'scatter',
        data: paretoPoints.map((p) => ({
          value: [coord(p, xMetric), coord(p, yMetric)],
          algorithm: p.algorithm,
          status: 'optimal',
        })),
        symbolSize: 14,
        itemStyle: {
          color: optimalColor,
          borderWidth: 2,
          borderColor: ct.surface,
        },
        z: 10,
      },
      // Dominated points
      {
        name: 'Dominated',
        type: 'scatter',
        data: dominatedPoints.map((p) => ({
          value: [coord(p, xMetric), coord(p, yMetric)],
          algorithm: p.algorithm,
          status: 'dominated',
        })),
        symbolSize: 10,
        itemStyle: {
          color: dominatedColor,
          borderWidth: 1,
          borderColor: ct.surface,
        },
        z: 10,
      },
    ]

    return {
      tooltip: {
        trigger: 'item',
        textStyle: { fontSize: 12 },
        formatter: (params: TooltipComponentFormatterCallbackParams) => {
          const parsed = extractParetoTooltipData(params)
          if (!parsed) return ''
          const isPareto =
            parsed.status !== null
              ? parsed.status === 'optimal'
              : !dominatedPoints.some((d) => d.algorithm === parsed.algorithm)
          const statusBadge = isPareto
            ? `<span style="color:${optimalColor};">● Pareto optimal</span>`
            : `<span style="color:${dominatedColor};">● Dominated</span>`

          return `
            <div style="padding: 8px;">
              <div style="font-weight: bold; margin-bottom: 4px;">${parsed.algorithm}</div>
              <div>${statusBadge}</div>
              <div style="margin-top: 4px;">
                ${METRIC_LABELS[xMetric]}: <strong>${parsed.coords[0].toFixed(2)}</strong>
              </div>
              <div>
                ${METRIC_LABELS[yMetric]}: <strong>${parsed.coords[1].toFixed(2)}</strong>
              </div>
            </div>
          `
        },
      },
      legend: {
        data: ['Pareto optimal', 'Dominated'],
        bottom: 0,
        textStyle: { fontSize: 12 },
      },
      xAxis: {
        type: 'value',
        name: METRIC_LABELS[xMetric],
        nameLocation: 'center',
        nameGap: 30,
        nameTextStyle: { fontSize: 12 },
        axisLine: { show: true },
      },
      yAxis: {
        type: 'value',
        name: METRIC_LABELS[yMetric],
        nameLocation: 'center',
        nameGap: 50,
        nameTextStyle: { fontSize: 12 },
        axisLine: { show: true },
      },
      grid: {
        top: 20,
        right: 30,
        bottom: 50,
        left: 70,
      },
      series,
    }
  }, [validPoints, xMetric, yMetric, ct])

  const paretoCount = validPoints.filter((p) => !p.is_dominated).length
  const dominatedCount = validPoints.filter((p) => p.is_dominated).length

  return (
    <ChartCard
      title={title}
      description="Non-dominated solutions represent the best trade-offs between objectives"
      legend={[
        { label: 'Optimal', value: paretoCount, color: '--success-solid', shape: 'dot' },
        { label: 'Dominated', value: dominatedCount, color: '--status-gray', shape: 'dot' },
      ]}
      empty={validPoints.length === 0 ? 'No completed runs' : false}
      height={height}
    >
      <div role="img" aria-label={`Pareto frontier plot: ${paretoCount} optimal solutions and ${dominatedCount} dominated solutions`}>
        <EChartsBase option={option} height={height} />
      </div>
    </ChartCard>
  )
}
