'use client'

import { useEffect, useState, useMemo, useRef, useCallback, forwardRef, useImperativeHandle } from 'react'
import type { EChartsOption, ECharts } from 'echarts'
import { EChartsBase } from '@/components/charts/echarts-base'
import { ChartCard } from '@/components/charts/chart-card'
import { Button } from '@/components/ui'
import { Eye, EyeOff, ImageDown } from 'lucide-react'
import { Badge } from '@/components/ui'

// Pre-defined colors for up to 5 algorithms
const ALGORITHM_COLORS = [
  '#3b82f6', // blue
  '#ef4444', // red
  '#10b981', // green
  '#f59e0b', // amber
  '#8b5cf6', // violet
]

export interface AlgorithmData {
  name: string
  data: number[]
  color: string
  ci_upper?: number[] // confidence interval upper bound
  ci_lower?: number[] // confidence interval lower bound
}

interface OverlaidTimeSeriesChartProps {
  algorithms: AlgorithmData[]
  hours: number[]
  title?: string
  yAxisLabel?: string
  xAxisLabel?: string
  height?: number
  showConfidenceIntervals?: boolean
}


function readHoverIndex(chart: ECharts, event: unknown, maxIndex: number): number | null {
  if (!event || typeof event !== 'object') return null
  const source = 'event' in event && event.event && typeof event.event === 'object' ? event.event : event
  if (!source || typeof source !== 'object' || !('offsetX' in source)) return null
  const offsetX = source.offsetX
  if (typeof offsetX !== 'number' || !Number.isFinite(offsetX)) return null
  const converted = chart.convertFromPixel({ xAxisIndex: 0 }, offsetX)
  const value = Array.isArray(converted) ? converted[0] : converted
  if (typeof value !== 'number' || !Number.isFinite(value)) return null
  return Math.max(0, Math.min(maxIndex, Math.round(value)))
}

function updateHoverGraphic(
  chart: ECharts,
  index: number | null,
  algorithms: AlgorithmData[],
  visibleAlgorithms: Set<string>,
) {
  if (chart.isDisposed()) return
  if (index == null) {
    chart.setOption({ graphic: [] }, { replaceMerge: ['graphic'], silent: true })
    return
  }
  const x = chart.convertToPixel({ xAxisIndex: 0 }, index)
  if (typeof x !== 'number' || !Number.isFinite(x)) return
  const graphics: Array<Record<string, unknown>> = [{
    id: 'algorithm-hover-line',
    type: 'line',
    shape: { x1: x, y1: 0, x2: x, y2: chart.getHeight() },
    style: { stroke: '#94a3b8', lineWidth: 2, lineDash: [] },
    silent: true,
    z: 100,
  }]
  algorithms.forEach((algorithm, indexInSeries) => {
    if (!visibleAlgorithms.has(algorithm.name)) return
    const value = algorithm.data[index]
    if (!Number.isFinite(value)) return
    const y = chart.convertToPixel({ yAxisIndex: 0 }, value)
    if (typeof y !== 'number' || !Number.isFinite(y)) return
    const color = algorithm.color || ALGORITHM_COLORS[indexInSeries % ALGORITHM_COLORS.length]
    graphics.push({
      id: `algorithm-hover-point-${algorithm.name}`,
      type: 'circle',
      shape: { cx: x, cy: y, r: 4 },
      style: { fill: color, stroke: '#ffffff', lineWidth: 2 },
      silent: true,
      z: 101,
    })
  })
  chart.setOption({ graphic: graphics }, { replaceMerge: ['graphic'], silent: true })
}
export interface OverlaidTimeSeriesChartHandle {
  exportToPNG: () => void
}

export const OverlaidTimeSeriesChart = forwardRef<OverlaidTimeSeriesChartHandle, OverlaidTimeSeriesChartProps>(function OverlaidTimeSeriesChart({
  algorithms,
  hours,
  title = 'Algorithm comparison',
  yAxisLabel = 'Power (kW)',
  xAxisLabel = 'Hour',
  height = 400,
  showConfidenceIntervals = false,
}, ref) {
  const [visibleAlgorithms, setVisibleAlgorithms] = useState<Set<string>>(
    new Set(algorithms.map((a) => a.name)),
  )
  const previousAlgorithmNamesRef = useRef(new Set(algorithms.map((algorithm) => algorithm.name)))
  const algorithmNamesKey = algorithms.map((algorithm) => algorithm.name).join('\u0000')

  useEffect(() => {
    const nextNames = new Set(algorithms.map((algorithm) => algorithm.name))
    const previousNames = previousAlgorithmNamesRef.current
    setVisibleAlgorithms((current) => {
      const next = new Set([...current].filter((name) => nextNames.has(name)))
      algorithms.forEach((algorithm) => {
        if (!previousNames.has(algorithm.name)) next.add(algorithm.name)
      })
      return next
    })
    previousAlgorithmNamesRef.current = nextNames
  }, [algorithmNamesKey])
  const chartInstanceRef = useRef<ECharts | null>(null)

  const handleChartReady = useCallback((chart: ECharts) => {
    chartInstanceRef.current = chart
  }, [])

  const exportToPNG = useCallback(() => {
    const chart = chartInstanceRef.current
    if (!chart) return

    const dataUrl = chart.getDataURL({
      type: 'png',
      pixelRatio: 2,
      backgroundColor: '#ffffff',
    })

    const link = document.createElement('a')
    link.href = dataUrl
    link.download = `${title.replace(/\s+/g, '-').toLowerCase()}.png`
    link.click()
  }, [title])

  useImperativeHandle(ref, () => ({
    exportToPNG,
  }), [exportToPNG])

  const toggleAlgorithm = (name: string) => {
    const next = new Set(visibleAlgorithms)
    if (next.has(name)) {
      next.delete(name)
    } else {
      next.add(name)
    }
    setVisibleAlgorithms(next)
  }

  const option: EChartsOption = useMemo(() => {
    const series: EChartsOption['series'] = []

    algorithms.forEach((algo, idx) => {
      const isVisible = visibleAlgorithms.has(algo.name)
      const color = algo.color || ALGORITHM_COLORS[idx % ALGORITHM_COLORS.length]

      // Confidence interval band (area between ci_lower and ci_upper)
      if (
        isVisible &&
        showConfidenceIntervals &&
        algo.ci_upper &&
        algo.ci_lower &&
        algo.ci_upper.length > 0
      ) {
        // Upper bound line (invisible, used for area)
        series.push({
          name: `${algo.name} (CI upper)`,
          type: 'line',
          data: algo.ci_upper,
          lineStyle: { opacity: 0 },
          symbol: 'none',
          stack: `ci-${algo.name}`,
          areaStyle: { opacity: 0 },
          z: 0,
        })
        // Lower bound (invisible, area fills between this and stacked upper)
        series.push({
          name: `${algo.name} (CI)`,
          type: 'line',
          data: algo.ci_lower.map((lower, i) => {
            const upper = algo.ci_upper![i] ?? lower
            return upper - lower
          }),
          lineStyle: { opacity: 0 },
          symbol: 'none',
          stack: `ci-${algo.name}`,
          areaStyle: {
            color,
            opacity: 0.15,
          },
          z: 0,
        })
      }

      // Main line
      series.push({
        name: algo.name,
        type: 'line',
        data: isVisible ? algo.data : algo.data.map(() => null),
        smooth: false,
        symbol: 'none',
        lineStyle: {
          width: 2,
          color,
          opacity: isVisible ? 1 : 0,
        },
        itemStyle: { color },
        z: 10,
        emphasis: {
          lineStyle: { width: 3 },
        },
      })
    })

    return {
      tooltip: {
        trigger: 'axis',
        showContent: false,
        axisPointer: {
          type: 'line',
          lineStyle: { color: '#94a3b8', width: 2, type: 'solid' },
        },
      },
      legend: {
        data: algorithms.map((a) => a.name),
        bottom: 0,
        itemWidth: 12,
        itemHeight: 8,
        textStyle: { fontSize: 11 },
        selected: Object.fromEntries(
          algorithms.map((a) => [a.name, visibleAlgorithms.has(a.name)]),
        ),
      },
      grid: {
        left: '3%',
        right: '4%',
        top: '5%',
        bottom: '12%',
        containLabel: true,
      },
      xAxis: {
        type: 'category',
        data: hours,
        name: xAxisLabel,
        nameLocation: 'middle',
        nameGap: 30,
        nameTextStyle: { fontSize: 12 },
        axisLabel: { fontSize: 11 },
        boundaryGap: false,
      },
      yAxis: {
        type: 'value',
        name: yAxisLabel,
        nameTextStyle: { fontSize: 12 },
        axisLabel: { fontSize: 11 },
        splitLine: {
          lineStyle: { type: 'dashed', opacity: 0.3 },
        },
      },
      series,
    }
  }, [algorithms, hours, visibleAlgorithms, showConfidenceIntervals, xAxisLabel, yAxisLabel])

  const toolbar = (
    <div className="flex items-center gap-2 flex-wrap">
      {algorithms.map((algo, idx) => {
        const isVisible = visibleAlgorithms.has(algo.name)
        const color =
          algo.color || ALGORITHM_COLORS[idx % ALGORITHM_COLORS.length]

        return (
          <Button
            key={algo.name}
              variant={isVisible ? 'default' : 'outline'}
            size="sm"
            onClick={() => toggleAlgorithm(algo.name)}
            className="gap-1.5"
            aria-label={`${isVisible ? 'Hide' : 'Show'} ${algo.name.replace('_', ' ')} algorithm`}
            aria-pressed={isVisible}
          >
            {isVisible ? (
              <Eye className="h-3.5 w-3.5" aria-hidden="true" />
            ) : (
              <EyeOff className="h-3.5 w-3.5" aria-hidden="true" />
            )}
            <div
              className="w-2.5 h-2.5 rounded-full"
              style={{ backgroundColor: color }}
              aria-hidden="true"
            />
            {algo.name.replace('_', ' ')}
          </Button>
        )
      })}
      {algorithms.length > 4 && (
        <Badge variant="neutral" className="text-xs">
          Tip: select 2-4 for best visibility
        </Badge>
      )}
      <Button
        variant="outline"
        size="sm"
        onClick={exportToPNG}
        className="gap-1.5 ml-auto"
        aria-label="Export chart as PNG image"
      >
        <ImageDown className="h-3.5 w-3.5" aria-hidden="true" data-icon="inline-start" />
        Export PNG
      </Button>
    </div>
  )

  const hasAnyData = algorithms.some((a) => a.data.length > 0)

  return (
    <ChartCard
      title={title}
      description={`${algorithms.filter((a) => visibleAlgorithms.has(a.name)).length} of ${algorithms.length} algorithms visible`}
      actions={toolbar}
      height={height}
      error={
        algorithms.length === 0 ? 'No algorithms to display' : undefined
      }
    >
      {hasAnyData ? (
        <div role="img" aria-label={`${title}: Time series comparison chart showing ${algorithms.filter((a) => visibleAlgorithms.has(a.name)).length} algorithms`}>
          <EChartsBase
            option={option}
            height={height - 100}
            onChartReady={handleChartReady}
            onEvents={{
              mousemove: (event) => {
                const chart = chartInstanceRef.current
                if (!chart) return
                const index = readHoverIndex(chart, event, hours.length - 1)
                if (index != null) updateHoverGraphic(chart, index, algorithms, visibleAlgorithms)
              },
              globalout: () => {
                const chart = chartInstanceRef.current
                if (chart) updateHoverGraphic(chart, null, algorithms, visibleAlgorithms)
              },
              legendselectchanged: (event) => {
                if (!event || typeof event !== 'object' || !('selected' in event)) return
                const selected = event.selected as Record<string, boolean>
                if (!selected) return
                setVisibleAlgorithms(new Set(
                  algorithms
                    .map((algorithm) => algorithm.name)
                    .filter((name) => selected[name] !== false),
                ))
              },
            }}
          />
        </div>
      ) : (
        <div className="flex items-center justify-center h-full text-(--text-soft) text-sm" role="status">
          No time series data available for selected algorithms
        </div>
      )}
    </ChartCard>
  )
})
