'use client'

import { useMemo, useState } from 'react'
import type { EChartsOption, TooltipComponentFormatterCallbackParams } from 'echarts'
import { EChartsBase } from '@/components/charts/echarts-base'
import { colorRamp, useChartTheme } from '@/hooks/use-chart-theme'
import { ChartCard, ToggleGroup, ToggleGroupItem } from '@/components/ui'

export interface HeatmapDataPoint {
  hour: number
  asset: string
  value: number // positive = export, negative = import
}

interface DispatchHeatmapProps {
  data: HeatmapDataPoint[]
  assets?: string[]
  title?: string
  height?: number
  hours?: number[]
}

function parseHeatmapTuple(raw: unknown): [number, number, number] | null {
  if (!Array.isArray(raw) || raw.length < 3) return null
  const [hourIdx, assetIdx, value] = raw
  if (
    typeof hourIdx !== 'number' ||
    typeof assetIdx !== 'number' ||
    typeof value !== 'number' ||
    !Number.isFinite(hourIdx) ||
    !Number.isFinite(assetIdx) ||
    !Number.isFinite(value)
  ) {
    return null
  }
  return [hourIdx, assetIdx, value]
}

export function DispatchHeatmap({
  data,
  assets,
  title = 'Dispatch schedule',
  height = 350,
  hours,
}: DispatchHeatmapProps) {
  const [selectedAsset, setSelectedAsset] = useState<string | null>(null)

  const finiteData = useMemo(
    () => data.filter((point) => Number.isFinite(point.hour) && Number.isFinite(point.value)),
    [data],
  )

  const uniqueAssets = useMemo(() => {
    if (assets) return assets
    return [...new Set(finiteData.map((d) => d.asset))]
  }, [finiteData, assets])

  const uniqueHours = useMemo(() => {
    if (hours) return hours.filter((h) => Number.isFinite(h))
    return [...new Set(finiteData.map((d) => d.hour))].sort((a, b) => a - b)
  }, [finiteData, hours])

  const maxValue = useMemo(() => {
    let maxAbs = 1
    for (const point of finiteData) {
      const abs = Math.abs(point.value)
      if (abs > maxAbs) maxAbs = abs
    }
    return maxAbs
  }, [finiteData])

  const chartTheme = useChartTheme()
  const option: EChartsOption = useMemo(() => {
    const assetsToShow = selectedAsset ? [selectedAsset] : uniqueAssets

    const seriesData: [number, number, number][] = []
    for (const point of finiteData) {
      const yIdx = assetsToShow.indexOf(point.asset)
      if (yIdx < 0) continue
      const xIdx = uniqueHours.indexOf(point.hour)
      if (xIdx < 0) continue
      seriesData.push([xIdx, yIdx, point.value])
    }

    return {
      tooltip: {
        position: 'top',
        textStyle: { fontSize: 12 },
        formatter: (params: TooltipComponentFormatterCallbackParams) => {
          const item = Array.isArray(params) ? params[0] : params
          const tuple = parseHeatmapTuple(item?.data) ?? parseHeatmapTuple(item?.value)
          if (!tuple) return ''
          const [hourIdx, assetIdx, value] = tuple
          const hour = uniqueHours[hourIdx] ?? hourIdx
          const asset = assetsToShow[assetIdx] ?? 'Unknown'
          const direction = value >= 0 ? 'Export' : 'Import'
          const absValue = Math.abs(value).toFixed(2)
          return `
            <div style="padding: 8px;">
              <div style="font-weight: bold; margin-bottom: 4px;">${asset}</div>
              <div>Hour: <strong>${hour}</strong></div>
              <div>Direction: <strong>${direction}</strong></div>
              <div>Power: <strong>${absValue} kW</strong></div>
            </div>
          `
        },
      },
      grid: {
        top: 10,
        right: 30,
        bottom: 50,
        left: uniqueAssets.length > 3 ? 100 : 80,
      },
      xAxis: {
        type: 'category',
        data: uniqueHours.map((h) => `H${h}`),
        splitArea: { show: true },
        axisLabel: {
          fontSize: 10,
          interval: Math.max(0, Math.floor(uniqueHours.length / 24) - 1),
          rotate: 45,
        },
      },
      yAxis: {
        type: 'category',
        data: assetsToShow,
        splitArea: { show: true },
        axisLabel: { fontSize: 11 },
      },
      visualMap: {
        min: -maxValue,
        max: maxValue,
        calculable: true,
        orient: 'horizontal',
        left: 'center',
        bottom: 0,
        // Diverging ramp: import (blue) → neutral surface → export (red).
        inRange: {
          color: [
            ...colorRamp(chartTheme.status.blue, chartTheme.surface, 4),
            ...colorRamp(chartTheme.surface, chartTheme.status.red, 4).slice(1),
          ],
        },
        text: ['Export', 'Import'],
        textStyle: { fontSize: 10 },
      },
      series: [
        {
          name: 'Power flow',
          type: 'heatmap',
          data: seriesData,
          label: { show: false },
          emphasis: {
            itemStyle: { borderColor: chartTheme.textColor, borderWidth: 1 },
          },
        },
      ],
    }
  }, [finiteData, uniqueAssets, uniqueHours, maxValue, selectedAsset, chartTheme])

  return (
    <ChartCard
      title={title}
      description="Hourly power per asset (kW)"
      actions={uniqueAssets.length > 0 && (
        <ToggleGroup
          type="single"
          size="sm"
          value={selectedAsset ?? 'all'}
          onValueChange={(value) => setSelectedAsset(value === 'all' ? null : value)}
          aria-label="Filter by asset"
        >
          <ToggleGroupItem value="all">All</ToggleGroupItem>
          {uniqueAssets.map((asset) => (
            <ToggleGroupItem key={asset} value={asset}>
              {asset}
            </ToggleGroupItem>
          ))}
        </ToggleGroup>
      )}
      legend={[
        { label: 'Import', color: '--status-blue', shape: 'square' },
        { label: 'Idle', color: '--border-strong', shape: 'square' },
        { label: 'Export', color: '--status-red', shape: 'square' },
      ]}
      empty={finiteData.length === 0 ? 'No dispatch data' : false}
      height={height}
    >
      <div role="img" aria-label={`Dispatch schedule heatmap showing power flow over ${uniqueHours.length} hours for ${uniqueAssets.length} assets`}>
        <EChartsBase option={option} height={height} />
      </div>
    </ChartCard>
  )
}
