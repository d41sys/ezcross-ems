'use client'

import { useEffect, useMemo, useState } from 'react'
import { Badge, Link, Skeleton, Text } from '@/components/ui'
import {
  normalizeForecastRows,
  pointsFromLegacyChart,
  pointsFromRows,
  type ForecastPoint,
} from '@/components/forecasting/results/run-data'
import { getExperimentResults } from '@/lib/api/experiments'
import { formatNumber } from '@/lib/formatters'
import { cn } from '@/lib/utils'
import { useAgentToken } from './agent-provider'
import { LineChart, type LineSeries } from './line-chart'
import type { ForecastResult } from './tool-render/forecast-result'

const VERDICT = {
  better: { variant: 'success', text: (pct: string | null) => (pct ? `${pct} lower than Nominatie` : 'Better than Nominatie') },
  worse: { variant: 'danger', text: (pct: string | null) => (pct ? `${pct} higher than Nominatie` : 'Worse than Nominatie') },
  not_significant: { variant: 'warning', text: () => 'No clear gain over Nominatie' },
  no_baseline: { variant: 'neutral', text: () => 'No Nominatie to compare with' },
} as const

/** The chart shows the end of the test period: a week still reads as days at this width. */
const DAYS_SHOWN = 7

type Series = readonly ForecastPoint[] | 'loading' | null

/** The run's series from the results API; `null` when it has none or could not be loaded. */
function useSeries(experimentId: number): Series {
  const token = useAgentToken()
  const [loaded, setLoaded] = useState<{ id: number; points: ForecastPoint[] | null } | null>(null)
  useEffect(() => {
    if (!token) return
    let cancelled = false
    getExperimentResults(experimentId, token)
      .then(results => {
        const rows = normalizeForecastRows(results.forecastRows)
        const points = rows.length > 0 ? pointsFromRows(rows) : pointsFromLegacyChart(results.chartData)
        const lastDay = points.at(-1)?.day ?? 0
        const shown = points.filter(point => point.day > lastDay - DAYS_SHOWN)
        if (!cancelled) setLoaded({ id: experimentId, points: shown.length > 1 ? shown : null })
      })
      .catch(() => {
        if (!cancelled) setLoaded({ id: experimentId, points: null })
      })
    return () => {
      cancelled = true
    }
  }, [experimentId, token])
  if (!token) return null
  return loaded?.id === experimentId ? loaded.points : 'loading'
}

function SeriesChart({ points }: { points: readonly ForecastPoint[] }) {
  const { x, series } = useMemo(
    () => ({
      x: points.map(point => point.t),
      series: [
        { name: 'Measured', color: 'var(--text-muted)', values: points.map(point => point.actual) },
        { name: 'Forecast', color: 'var(--accent-text)', values: points.map(point => point.forecasted), area: true },
      ] satisfies LineSeries[],
    }),
    [points],
  )
  return <LineChart x={x} series={series} label="Forecast and measured values" />
}

/** A finished forecast run: its error, how that compares with the nomination, and the series itself. */
export function ForecastResultCard({ result }: { result: ForecastResult }) {
  const series = useSeries(result.experimentId)
  const verdict = result.verdict ? VERDICT[result.verdict] : null
  const pct = result.deltaPct === null ? null : `${formatNumber(Math.abs(result.deltaPct), 1)}%`
  const details = [
    result.horizonHours !== null && `${formatNumber(result.horizonHours)} h ahead`,
    result.scoredRows !== null && `${formatNumber(result.scoredRows)} rows scored`,
  ].filter(Boolean)

  return (
    <section
      data-slot="forecast-result"
      aria-label={`Forecast run ${result.experimentId}`}
      className={cn(
        'flex flex-col gap-3.5 rounded-lg border border-(--border-subtle) bg-linear-to-b to-(--surface-bg) to-60% p-3.5',
        result.verdict === 'better' ? 'from-(--accent-surface)' : 'from-(--surface-subtle)',
      )}
    >
      <header className="flex items-center justify-between gap-3">
        <Text as="h3" variant="body" weight="medium" truncate>
          {result.model ? `Forecast with ${result.model}` : 'Forecast'}
        </Text>
        <Link href={`/forecasting/${result.taskId}/result/${result.experimentId}`} size="sm" className="shrink-0">
          Open run #{result.experimentId}
        </Link>
      </header>

      <div className="flex flex-wrap items-end justify-between gap-x-3 gap-y-2">
        <div className="flex flex-col gap-1">
          <Text as="span" weight="semibold" className="text-[26px] leading-none tabular-nums">
            {formatNumber(result.mae, 1)}
          </Text>
          <Text as="span" size="xs" tone="soft">
            Mean absolute error
          </Text>
        </div>
        {verdict && (
          <Badge variant={verdict.variant} data-slot="forecast-verdict">
            {verdict.text(pct)}
          </Badge>
        )}
      </div>

      {series === 'loading' ? <Skeleton className="h-44 rounded-md" /> : series && <SeriesChart points={series} />}

      {details.length > 0 && (
        <Text as="p" size="xs" tone="muted" className="tabular-nums">
          {details.join(' · ')}
        </Text>
      )}
    </section>
  )
}
