'use client'

import { useMemo } from 'react'
import type { EChartsOption } from 'echarts'
import type { ExplanationArtifact, ExplanationSelection } from '@/types/explanation-artifact'
import { EChartsBase } from '@/components/charts/echarts-base'
import { useExplanationBlocks } from './use-explanation-blocks'
import { ChartCard, Text } from '@/components/ui'
import { sequentialRamp, useChartTheme } from '@/hooks/use-chart-theme'
import { humanize, payloadOf } from './evidence'

interface FeatureTimeHeatmapProps {
  selection: ExplanationSelection
  artifact: ExplanationArtifact
}

interface FeatureTimePayload {
  features?: string[]
  hours?: number[]
  matrix?: number[][]
  association_note?: string
}

const BLOCKS = ['feature_time_attribution']
const ROW_HEIGHT = 30
/** Room under the grid for the hour labels and the colour scale, which must never overlap. */
const AXIS_AND_SCALE = 72

export function FeatureTimeHeatmap({ selection, artifact }: FeatureTimeHeatmapProps) {
  const ct = useChartTheme()
  const { blocks, status, retry } = useExplanationBlocks(artifact.id, BLOCKS)
  const payload = payloadOf<FeatureTimePayload>(blocks.feature_time_attribution)
  const features = useMemo(() => payload?.features ?? [], [payload?.features])
  const matrix = useMemo(() => payload?.matrix ?? [], [payload?.matrix])
  const hours = useMemo(() => payload?.hours ?? Array.from({ length: 24 }, (_, i) => i), [payload?.hours])
  const hasData = features.length > 0 && matrix.length > 0
  const chartHeight = features.length * ROW_HEIGHT + AXIS_AND_SCALE + 16

  const option = useMemo<EChartsOption>(() => {
    const data: [number, number, number][] = []
    features.forEach((_, f) => hours.forEach((_, h) => data.push([h, f, Number((matrix[f]?.[h] ?? 0).toFixed(3))])))
    return {
      tooltip: {
        position: 'top',
        formatter: (p: unknown) => {
          const [h, f, v] = (p as { data: [number, number, number] }).data
          return `${String(hours[h]).padStart(2, '0')}:00 · ${humanize(features[f] ?? '')}<br/><b>${v.toFixed(3)}</b> |r|`
        },
      },
      grid: { left: 8, right: 8, top: 8, bottom: AXIS_AND_SCALE, containLabel: true },
      xAxis: {
        type: 'category',
        data: hours.map(h => `${h}h`),
        splitArea: { show: true },
        axisLabel: { fontSize: 9, interval: 1 },
      },
      yAxis: {
        type: 'category',
        data: features.map(humanize),
        splitArea: { show: true },
        axisLabel: { fontSize: 10, width: 130, overflow: 'truncate' },
      },
      visualMap: {
        min: 0,
        max: 1,
        calculable: true,
        orient: 'horizontal',
        left: 'center',
        bottom: 0,
        itemWidth: 10,
        itemHeight: 140,
        textStyle: { fontSize: 9 },
        inRange: { color: sequentialRamp(ct, 4) },
      },
      series: [
        {
          name: 'Association',
          type: 'heatmap',
          data,
          emphasis: { itemStyle: { borderColor: ct.textColor, borderWidth: 1 } },
        },
      ],
    }
  }, [features, hours, matrix, ct])

  return (
    <ChartCard
      title="Association by hour of day"
      description={payload?.association_note ?? 'Per-hour absolute correlation between each covariate and the target.'}
      actions={<Text size="xs" tone="muted">{selection.cohort ? 'All hours · not cohort-filtered' : '24 h cycle'}</Text>}
      height={Math.max(220, chartHeight)}
      loading={status === 'loading'}
      error={status === 'error' ? 'Hourly attribution could not be loaded.' : undefined}
      onRetry={retry}
      empty={
        hasData
          ? false
          : blocks.feature_time_attribution
            ? 'This run used no covariates, so there is no hourly association to show.'
            : 'Hourly association was not computed for this explanation — press Recompute.'
      }
    >
      <EChartsBase option={option} height={chartHeight} />
    </ChartCard>
  )
}
