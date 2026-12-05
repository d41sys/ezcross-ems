'use client'

/**
 * Optimization — Forecast review panel (Building → Forecast tab).
 *
 * "Preview forecast" pulls the real forecastRows from the most recent
 * completed forecasting run in the workspace and renders the same
 * ForecastChart used by the experiments results page (actual vs forecast,
 * P10–P90 band). States: loading (fetching a run) → running (no completed
 * forecasting run available yet) → chart with a link to the source run.
 */

import { useCallback, useEffect, useMemo, useState } from 'react'
import { CircleAlert, RefreshCw } from '@/components/ui/solar-icons'

import { Alert, AlertDescription, Button, EmptyState, Link, Skeleton, Spinner, Text } from '@/components/ui'
import { ForecastChart, type ChartPoint } from '@/components/experiments/results-chart'
import { getExperimentResults, getExperiments } from '@/lib/api/experiments'

function chartPointsFromForecastRows(
  rows: Array<Record<string, number | string | null>>,
): ChartPoint[] {
  const firstTimestamp = new Date(String(rows[0]?.timestamp ?? ''))
  const firstTime = Number.isNaN(firstTimestamp.getTime()) ? null : firstTimestamp.getTime()
  return rows.flatMap((row, index) => {
    const forecasted = Number(row.forecasted)
    const actual = Number(row.actual)
    if (!Number.isFinite(forecasted) || !Number.isFinite(actual)) return []
    const parsedDate = new Date(String(row.timestamp ?? ''))
    const dayFromTimestamp =
      firstTime !== null && !Number.isNaN(parsedDate.getTime())
        ? Math.floor((parsedDate.getTime() - firstTime) / 86_400_000) + 1
        : undefined
    const fallbackDay = Math.floor(index / 24) + 1
    const day =
      typeof row.day === 'number' && row.day > 0 ? row.day : dayFromTimestamp ?? fallbackDay
    const parsedHours = !Number.isNaN(parsedDate.getTime())
      ? `${String(parsedDate.getHours()).padStart(2, '0')}:${String(parsedDate.getMinutes()).padStart(2, '0')}`
      : `${String(index % 24).padStart(2, '0')}:00`
    const p10 = row.p10 != null && Number.isFinite(Number(row.p10)) ? Number(row.p10) : undefined
    const p90 = row.p90 != null && Number.isFinite(Number(row.p90)) ? Number(row.p90) : undefined
    return [
      {
        t: `D${day} ${parsedHours}`,
        day,
        actual,
        forecasted,
        ...(p10 !== undefined ? { p10 } : {}),
        ...(p90 !== undefined ? { p90 } : {}),
      },
    ]
  })
}

export function ForecastReviewPanel({ token, band }: { token: string; band: boolean }) {
  const [state, setState] = useState<'idle' | 'loading' | 'ready' | 'empty' | 'error'>('loading')
  const [rawPoints, setRawPoints] = useState<ChartPoint[]>([])
  const [runId, setRunId] = useState<number | null>(null)
  const [modelName, setModelName] = useState<string | null>(null)
  const [errorMsg, setErrorMsg] = useState<string | null>(null)
  const [reloadKey, setReloadKey] = useState(0)

  const loadPreview = useCallback(() => {
    setState('loading')
    setErrorMsg(null)
    setReloadKey((k) => k + 1)
  }, [])

  useEffect(() => {
    let cancelled = false
    ;(async () => {
      try {
        const experiments = await getExperiments(token)
        const fcRun = experiments
          .filter((e) => e.service === 'forecasting' && e.status === 'completed')
          .sort((a, b) => Number(new Date(b.createdAt)) - Number(new Date(a.createdAt)))[0]
        if (cancelled) return
        if (!fcRun) {
          setState('empty')
          return
        }
        const results = await getExperimentResults(fcRun.id, token)
        if (cancelled) return
        const rows = results.forecastRows ?? []
        const pts = chartPointsFromForecastRows(rows)
        if (pts.length === 0) {
          setState('empty')
          return
        }
        setRawPoints(pts)
        setRunId(fcRun.id)
        setModelName(
          (fcRun.modelSelection && Object.values(fcRun.modelSelection)[0]) || fcRun.engineName,
        )
        setState('ready')
      } catch {
        if (!cancelled) {
          setErrorMsg('Could not load the forecast preview. Is the API reachable?')
          setState('error')
        }
      }
    })()
    return () => {
      cancelled = true
    }
  }, [token, reloadKey])

  // Uncertainty toggle hides the P10-P90 band locally without refetching.
  const points = useMemo(
    () => (band ? rawPoints : rawPoints.map(({ p10: _p10, p90: _p90, ...rest }) => rest)),
    [band, rawPoints],
  )
  const lastDay = useMemo(() => {
    if (points.length === 0) return 1
    return Math.max(...points.map((p) => p.day ?? 1))
  }, [points])

  if (state === 'idle' || state === 'loading') {
    return (
      <div className="flex flex-col gap-2" aria-busy aria-label="Loading forecast preview">
        <div className="flex items-center gap-2">
          <Spinner size="xs" />
          <Text variant="small">Loading workspace forecast preview…</Text>
        </div>
        <Skeleton className="h-[280px] w-full" />
      </div>
    )
  }

  if (state === 'empty') {
    return (
      <EmptyState
        variant="dashed"
        size="compact"
        icon={<CircleAlert className="size-4" />}
        title="No completed forecast run yet in workspace."
        action={
          <Button type="button" variant="outline" size="sm" onClick={loadPreview}>
            <RefreshCw aria-hidden className="size-3.5" />
            Refresh
          </Button>
        }
      />
    )
  }

  if (state === 'error') {
    return (
      <Alert variant="danger">
        <AlertDescription>{errorMsg}</AlertDescription>
      </Alert>
    )
  }

  return (
    <div className="flex flex-col gap-2 border-t border-(--border-subtle) pt-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <Text variant="eyebrow">Forecast preview</Text>
        <div className="flex items-center gap-3">
          <Text mono size="xs" tone="soft" className="whitespace-nowrap">
            {modelName ?? 'model'} · EXP-{runId}
          </Text>
          <Link href={`/optimization/run/${runId}`} variant="subtle" size="sm" animation="arrow" className="text-xs">
            View results
          </Link>
        </div>
      </div>
      <ForecastChart
        data={points.slice(-Math.min(points.length, 24 * lastDay))}
        allData={points}
        height={280}
        minimal
      />
    </div>
  )
}
