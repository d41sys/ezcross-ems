'use client'

import { useMemo, useState } from 'react'
import type { EChartsOption } from 'echarts'
import { Info } from '@/components/ui/solar-icons'
import { EChartsBase } from '@/components/charts/echarts-base'
import { useChartTheme } from '@/hooks/use-chart-theme'
import { Button, ChartCard, Text, Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from '@/components/ui'
import { XAIDisclaimerBanner } from './xai-disclaimer'
import { cn } from '@/lib/utils'

export interface ShapChartProps {
  featureImportance: Record<string, number>
  topFeatures: string[]
  algorithm: string
  computationTime?: number | null
  shapMethod?: string
  loading?: boolean
  error?: string | null
  className?: string
}

interface FeatureData {
  name: string
  value: number
  absValue: number
}

export function ShapChart({
  featureImportance,
  topFeatures,
  algorithm,
  computationTime,
  shapMethod = 'KernelExplainer',
  loading = false,
  error = null,
  className,
}: ShapChartProps) {
  const [showAllFeatures, setShowAllFeatures] = useState(false)
  const ct = useChartTheme()

  const chartData = useMemo(() => {
    // Determine which features to display
    const featuresToShow = showAllFeatures
      ? Object.keys(featureImportance)
      : topFeatures.slice(0, 5)

    // Sort by absolute value descending
    const data: FeatureData[] = featuresToShow
      .map((name) => ({
        name,
        value: featureImportance[name] || 0,
        absValue: Math.abs(featureImportance[name] || 0),
      }))
      .sort((a, b) => b.absValue - a.absValue)

    return data
  }, [featureImportance, topFeatures, showAllFeatures])

  const option: EChartsOption = useMemo(() => {
    const featureNames = chartData.map((d) => d.name)
    const values = chartData.map((d) => d.value)

    return {
      grid: {
        left: '15%',
        right: '10%',
        top: '5%',
        bottom: '10%',
        containLabel: true,
      },
      xAxis: {
        type: 'value',
        name: 'Feature importance',
        nameLocation: 'middle',
        nameGap: 30,
        nameTextStyle: { fontSize: 12 },
        axisLabel: { fontSize: 11 },
      },
      yAxis: {
        type: 'category',
        data: featureNames,
        axisLabel: {
          fontSize: 11,
          color: ct.textColor,
          formatter: (value: string) => {
            // Truncate long feature names
            return value.length > 20 ? value.slice(0, 18) + '...' : value
          },
        },
        axisTick: {
          show: false,
        },
        axisLine: {
          show: false,
        },
      },
      tooltip: {
        trigger: 'axis',
        axisPointer: {
          type: 'shadow',
        },
        // eslint-disable-next-line @typescript-eslint/no-explicit-any
        formatter: (params: any) => {
          const data = params[0]
          const featureName = data.name
          const importance = data.value
          const direction = importance > 0 ? 'increases' : 'decreases'
          const absImportance = Math.abs(importance).toFixed(4)

          return `
            <div style="padding: 8px;">
              <div style="font-weight: 600; margin-bottom: 4px;">${featureName}</div>
              <div style="color: var(--text-muted);">
                Importance: <span style="font-weight: 500;">${absImportance}</span>
              </div>
              <div style="color: var(--text-muted); font-size: 11px; margin-top: 4px;">
                ${direction === 'increases' ? 'Positive' : 'Negative'} impact on cost
              </div>
            </div>
          `
        },
      },
      series: [
        {
          type: 'bar',
          data: values.map((value) => ({
            value,
            // Positive SHAP value raises cost (danger), negative lowers it (success).
            itemStyle: { color: value > 0 ? ct.danger : ct.success },
          })),
          label: {
            show: true,
            position: 'right',
            // eslint-disable-next-line @typescript-eslint/no-explicit-any
            formatter: (params: any) => {
              return Math.abs(params.value).toFixed(3)
            },
            fontSize: 10,
            color: ct.axisColor,
          },
          barMaxWidth: 40,
        },
      ],
    }
  }, [chartData, ct])

  const totalFeatures = Object.keys(featureImportance).length
  const displayedFeatures = chartData.length

  const toolbar = (
    <div className="flex items-center gap-2">
      {totalFeatures > 5 && (
        <Button
          variant="outline"
          size="sm"
          onClick={() => setShowAllFeatures(!showAllFeatures)}
          aria-pressed={showAllFeatures}
        >
          {showAllFeatures ? 'Show top 5' : `Show all ${totalFeatures}`}
        </Button>
      )}
      <TooltipProvider>
        <Tooltip>
          <TooltipTrigger asChild>
            <Button variant="ghost" size="icon-sm" aria-label="SHAP methodology information">
              <Info className="h-4 w-4" aria-hidden="true" />
            </Button>
          </TooltipTrigger>
          <TooltipContent side="left" className="max-w-xs">
            <div className="space-y-1">
              <Text size="sm">
                <Text as="span" weight="semibold">Method:</Text> {shapMethod}
              </Text>
              {computationTime && (
                <Text size="sm">
                  <Text as="span" weight="semibold">Computed in:</Text>{' '}
                  <Text as="span" mono className="text-numeric">{computationTime.toFixed(2)}s</Text>
                </Text>
              )}
              <Text size="sm" tone="soft">
                Positive values increase cost, negative values decrease cost.
              </Text>
            </div>
          </TooltipContent>
        </Tooltip>
      </TooltipProvider>
    </div>
  )

  return (
    <div className={cn('flex flex-col gap-4', className)}>
      <ChartCard
        title="Feature importance (SHAP)"
        description={`${algorithm} algorithm - Showing ${displayedFeatures} of ${totalFeatures} features`}
        actions={toolbar}
        legend={[
          { label: 'Increases cost', color: '--danger-solid', shape: 'square' },
          { label: 'Decreases cost', color: '--success-solid', shape: 'square' },
        ]}
        loading={loading}
        error={error}
        height={Math.max(300, chartData.length * 40 + 100)}
      >
        <div role="img" aria-label={`SHAP feature importance chart for ${algorithm} algorithm, showing ${displayedFeatures} features ranked by importance`}>
          <EChartsBase option={option} />
        </div>
      </ChartCard>
      <XAIDisclaimerBanner variant="compact" />
    </div>
  )
}
