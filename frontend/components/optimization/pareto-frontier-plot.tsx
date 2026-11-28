'use client'

import { useMemo } from 'react'
import type { EChartsOption } from 'echarts'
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

interface ParetoFrontierPlotProps {
  points: ParetoPoint[]
  xMetric?: 'cost_eur' | 'runtime_s' | 'emissions_kg'
  yMetric?: 'cost_eur' | 'runtime_s' | 'emissions_kg'
  title?: string
  height?: number
}

export function ParetoFrontierPlot({
  points,
  xMetric = 'runtime_s',
  yMetric = 'cost_eur',
  title = 'Pareto Frontier',
  height = 400,
}: ParetoFrontierPlotProps) {
  const ct = useChartTheme()
  const option: EChartsOption = useMemo(() => {
    const optimalColor = ct.success
    const dominatedColor = ct.status.gray
    const paretoPoints = points.filter((p) => !p.is_dominated)
    const dominatedPoints = points.filter((p) => p.is_dominated)

    const getCoord = (point: ParetoPoint, metric: string): number => {
      if (metric === 'emissions_kg') return point.emissions_kg ?? 0
      return point[metric as keyof ParetoPoint] as number
    }

    // Draw Pareto frontier line connecting optimal points (sorted by x)
    const sortedPareto = [...paretoPoints].sort(
      (a, b) => getCoord(a, xMetric) - getCoord(b, xMetric),
    )

    const series: NonNullable<EChartsOption['series']> = [
      // Pareto frontier line
      ...(sortedPareto.length > 1
        ? [
            {
              name: 'Pareto Frontier',
              type: 'line' as const,
              data: sortedPareto.map((p) => [getCoord(p, xMetric), getCoord(p, yMetric)]),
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
        name: 'Pareto Optimal',
        type: 'scatter',
        data: paretoPoints.map((p) => ({
          value: [getCoord(p, xMetric), getCoord(p, yMetric)],
          algorithm: p.algorithm,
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
          value: [getCoord(p, xMetric), getCoord(p, yMetric)],
          algorithm: p.algorithm,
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

    const metricLabels: Record<string, string> = {
      cost_eur: 'Cost (EUR)',
      runtime_s: 'Runtime (seconds)',
      emissions_kg: 'Emissions (kg CO₂)',
    }

    return {
      tooltip: {
        trigger: 'item',
        textStyle: { fontSize: 12 },
        // eslint-disable-next-line @typescript-eslint/no-explicit-any
        formatter: (params: any) => {
          const algo = params.data?.algorithm || 'Unknown'
          const isPareto = !dominatedPoints.find((d) => d.algorithm === algo)
          const statusBadge = isPareto
            ? `<span style="color:${optimalColor};">● Pareto Optimal</span>`
            : `<span style="color:${dominatedColor};">● Dominated</span>`

          return `
            <div style="padding: 8px;">
              <div style="font-weight: bold; margin-bottom: 4px;">${algo}</div>
              <div>${statusBadge}</div>
              <div style="margin-top: 4px;">
                ${metricLabels[xMetric]}: <strong>${params.value[0].toFixed(2)}</strong>
              </div>
              <div>
                ${metricLabels[yMetric]}: <strong>${params.value[1].toFixed(2)}</strong>
              </div>
            </div>
          `
        },
      },
      legend: {
        data: ['Pareto Optimal', 'Dominated'],
        bottom: 0,
        textStyle: { fontSize: 12 },
      },
      xAxis: {
        type: 'value',
        name: metricLabels[xMetric],
        nameLocation: 'center',
        nameGap: 30,
        nameTextStyle: { fontSize: 12 },
        axisLine: { show: true },
      },
      yAxis: {
        type: 'value',
        name: metricLabels[yMetric],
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
  }, [points, xMetric, yMetric, ct])

  const paretoCount = points.filter((p) => !p.is_dominated).length
  const dominatedCount = points.filter((p) => p.is_dominated).length

  return (
    <ChartCard
      title={title}
      description="Non-dominated solutions represent the best trade-offs between objectives"
      legend={[
        { label: 'Optimal', value: paretoCount, color: '--success-solid', shape: 'dot' },
        { label: 'Dominated', value: dominatedCount, color: '--status-gray', shape: 'dot' },
      ]}
      empty={points.length === 0 ? 'No completed runs' : false}
      height={height}
    >
      <div role="img" aria-label={`Pareto frontier plot: ${paretoCount} optimal solutions and ${dominatedCount} dominated solutions`}>
        <EChartsBase option={option} height={height} />
      </div>
    </ChartCard>
  )
}
