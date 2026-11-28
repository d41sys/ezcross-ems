'use client'

import { useMemo } from 'react'
import type { ExplanationArtifact, ExplanationSelection } from '@/types/explanation-artifact'
import { useExplanationBlocks } from './use-explanation-blocks'
import { Badge, ChartCard, Text } from '@/components/ui'
import { EnergyTimeSeriesChart } from '@/components/charts/energy-time-series-chart'
import { forecastSeries } from '@/components/charts/forecast-series'
import {
  type ResidualsPayload,
  type UncertaintyPayload,
  bandCoverage,
  cohortLabel,
  errorStats,
  formatPointTime,
  formatQuantity,
  highErrorThreshold,
  matchesCohort,
  payloadOf,
} from './evidence'

interface LinkedTimeSeriesProps {
  selection: ExplanationSelection
  artifact: ExplanationArtifact
}

const REQUIRED_BLOCKS = ['residuals']
const OPTIONAL_BLOCKS = ['uncertainty']

/** Forecast vs actual over the validation window, filtered to the cohort picked in the rail. */
export function LinkedTimeSeries({ selection, artifact }: LinkedTimeSeriesProps) {
  const { blocks, status, retry } = useExplanationBlocks(artifact.id, REQUIRED_BLOCKS, OPTIONAL_BLOCKS)
  const residuals = blocks.residuals ?? null
  const residualPayload = payloadOf<ResidualsPayload>(residuals)
  const uncertaintyPayload = payloadOf<UncertaintyPayload>(blocks.uncertainty)
  const units = residuals?.units ?? ''
  const cohort = selection.cohort

  const view = useMemo(() => {
    const threshold = highErrorThreshold(residualPayload?.summary?.mae)
    const points = (residualPayload?.series ?? []).filter(p => matchesCohort(p, cohort, threshold))
    const bandAt = new Map((uncertaintyPayload?.series ?? []).map(u => [u.timestamp ?? u.t, u]))
    const bands = points.map(p => bandAt.get(p.timestamp ?? p.t))
    const hasBand = bands.some(b => b != null)
    return {
      points,
      stats: errorStats(points),
      coverage: bandCoverage(bands.filter(b => b != null)),
      labels: points.map(formatPointTime),
      series: forecastSeries({
        actual: points.map(p => p.actual),
        forecast: points.map(p => p.forecasted),
        lower: hasBand ? bands.map(b => b?.p10) : [],
        upper: hasBand ? bands.map(b => b?.p90) : [],
        unit: units,
      }),
    }
  }, [residualPayload, uncertaintyPayload, cohort, units])

  const label = cohortLabel(cohort)

  return (
    <ChartCard
      title="Forecast vs actual"
      description={`${artifact.target} · validation window${label ? ` · ${label} only` : ''}`}
      actions={
        label ? (
          <Badge variant="neutral" size="xs" mono>
            {label} · {view.points.length} steps
          </Badge>
        ) : undefined
      }
      height={400}
      loading={status === 'loading'}
      error={status === 'error' ? 'Residuals could not be loaded.' : undefined}
      onRetry={retry}
      empty={view.points.length === 0 ? `No validation residuals${label ? ` for ${label}` : ''}.` : false}
    >
      <EnergyTimeSeriesChart labels={view.labels} series={view.series} height={300} className="rounded-token-lg border-0 bg-transparent p-0" />

      <dl className="mt-3 grid grid-cols-3 gap-4 border-t border-(--border-subtle) pt-3 text-center">
        <Stat label={label ? `MAE · ${label}` : 'MAE'} value={formatQuantity(view.stats.mae, units)} />
        <Stat label={label ? `RMSE · ${label}` : 'RMSE'} value={formatQuantity(view.stats.rmse, units)} />
        <Stat label="P10–P90 coverage" value={view.coverage != null ? `${Math.round(view.coverage * 100)}%` : '—'} />
      </dl>
    </ChartCard>
  )
}

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex min-w-0 flex-col-reverse gap-1">
      <Text as="dt" variant="eyebrow" size="xs" tone="muted" truncate>{label}</Text>
      <Text as="dd" mono size="lg" weight="semibold" tone="default">{value}</Text>
    </div>
  )
}
