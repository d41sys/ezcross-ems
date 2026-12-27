'use client'

import { useEffect, useId, useMemo, useState, type PointerEvent } from 'react'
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

const W = 100
const H = 40

/** Forecast over measured, drawn once from left to right. The pointer reads both values at one time. */
function SeriesChart({ points }: { points: readonly ForecastPoint[] }) {
  const gradient = useId()
  const [at, setAt] = useState<number | null>(null)
  const { forecast, measured } = useMemo(() => {
    let low = Infinity
    let high = -Infinity
    for (const { actual, forecasted } of points) {
      low = Math.min(low, actual, forecasted)
      high = Math.max(high, actual, forecasted)
    }
    const span = high - low || 1
    const line = (key: 'actual' | 'forecasted') =>
      points
        .map((point, i) => `${((i / (points.length - 1)) * W).toFixed(2)} ${(H - 1 - ((point[key] - low) / span) * (H - 3)).toFixed(2)}`)
        .join('L')
    return { forecast: line('forecasted'), measured: line('actual') }
  }, [points])

  const point = at === null ? null : points[at]
  const onPointerMove = (event: PointerEvent<HTMLDivElement>) => {
    const box = event.currentTarget.getBoundingClientRect()
    const share = Math.min(1, Math.max(0, (event.clientX - box.left) / box.width))
    setAt(Math.round(share * (points.length - 1)))
  }

  return (
    <figure className="flex flex-col gap-2">
      <figcaption className="flex h-4 items-center gap-3">
        <LegendItem label="Forecast" value={point?.forecasted} swatch="bg-(--accent-text)" />
        <LegendItem label="Measured" value={point?.actual} swatch="bg-(--text-muted)" />
      </figcaption>
      <div className="relative h-28" onPointerMove={onPointerMove} onPointerLeave={() => setAt(null)}>
        <svg
          viewBox={`0 0 ${W} ${H}`}
          preserveAspectRatio="none"
          fill="none"
          strokeWidth="1.5"
          strokeLinejoin="round"
          role="img"
          aria-label={`Forecast and measured values, ${points[0]!.t} to ${points.at(-1)!.t}`}
          className="agent-wipe size-full"
        >
          <defs>
            <linearGradient id={gradient} x1="0" y1="0" x2="0" y2="1">
              <stop offset="0" stopColor="var(--accent-text)" stopOpacity="0.28" />
              <stop offset="1" stopColor="var(--accent-text)" stopOpacity="0" />
            </linearGradient>
          </defs>
          <path d={`M0 ${H}L${forecast}L${W} ${H}Z`} fill={`url(#${gradient})`} />
          <path d={`M${measured}`} stroke="var(--text-muted)" vectorEffect="non-scaling-stroke" />
          <path d={`M${forecast}`} stroke="var(--accent-text)" vectorEffect="non-scaling-stroke" />
        </svg>
        {at !== null && (
          <span
            aria-hidden="true"
            className="pointer-events-none absolute inset-y-0 w-px bg-(--border-strong)"
            style={{ left: `${(at / (points.length - 1)) * 100}%` }}
          />
        )}
      </div>
      <Text as="div" size="xs" tone="muted" className="flex h-4 items-center justify-between tabular-nums">
        {point ? (
          <span>{point.t}</span>
        ) : (
          <>
            <span>{points[0]!.t}</span>
            <span>{points.at(-1)!.t}</span>
          </>
        )}
      </Text>
    </figure>
  )
}

function LegendItem({ label, value, swatch }: { label: string; value: number | undefined; swatch: string }) {
  return (
    <Text as="span" size="xs" tone="soft" className="flex items-center gap-1.5 whitespace-nowrap">
      <span aria-hidden="true" className={cn('h-0.5 w-3 rounded-full', swatch)} />
      {label}
      {value !== undefined && (
        <Text as="span" size="xs" weight="medium" className="tabular-nums">
          {formatNumber(value, 1)}
        </Text>
      )}
    </Text>
  )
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

      {series === 'loading' ? <Skeleton className="h-40 rounded-md" /> : series && <SeriesChart points={series} />}

      {details.length > 0 && (
        <Text as="p" size="xs" tone="muted" className="tabular-nums">
          {details.join(' · ')}
        </Text>
      )}
    </section>
  )
}
