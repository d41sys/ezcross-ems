'use client'

import { useMemo, useState } from 'react'
import type { EChartsOption } from 'echarts'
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

export function DispatchHeatmap({
  data,
  assets,
  title = 'Dispatch Schedule',
  height = 350,
  hours,
}: DispatchHeatmapProps) {
  const [selectedAsset, setSelectedAsset] = useState<string | null>(null)

  const uniqueAssets = useMemo(() => {
    if (assets) return assets
    return [...new Set(data.map((d) => d.asset))]
  }, [data, assets])

  const uniqueHours = useMemo(() => {
    if (hours) return hours
    return [...new Set(data.map((d) => d.hour))].sort((a, b) => a - b)
  }, [data, hours])

  const maxValue = useMemo(() => {
    const vals = data.map((d) => Math.abs(d.value))
    return Math.max(...vals, 1)
  }, [data])

  const chartTheme = useChartTheme()
  const option: EChartsOption = useMemo(() => {
    const assetsToShow = selectedAsset ? [selectedAsset] : uniqueAssets

    const seriesData: [number, number, number][] = data
      .filter((d) => assetsToShow.includes(d.asset))
      .map((d) => {
        const xIdx = uniqueHours.indexOf(d.hour)
        const yIdx = assetsToShow.indexOf(d.asset)
        return [xIdx, yIdx, d.value]
      })

    return {
      tooltip: {
        position: 'top',
        textStyle: { fontSize: 12 },
        // eslint-disable-next-line @typescript-eslint/no-explicit-any
        formatter: (params: any) => {
          const [hourIdx, assetIdx, value] = params.data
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
          name: 'Power Flow',
          type: 'heatmap',
          data: seriesData,
          label: { show: false },
          emphasis: {
            itemStyle: { borderColor: chartTheme.textColor, borderWidth: 1 },
          },
        },
      ],
    }
  }, [data, uniqueAssets, uniqueHours, maxValue, selectedAsset, chartTheme])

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
      empty={data.length === 0 ? 'No dispatch data' : false}
      height={height}
    >
      <div role="img" aria-label={`Dispatch schedule heatmap showing power flow over ${uniqueHours.length} hours for ${uniqueAssets.length} assets`}>
        <EChartsBase option={option} height={height} />
      </div>
    </ChartCard>
  )
}
