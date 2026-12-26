'use client'

import { useEffect, useMemo, useState } from 'react'
import Link from 'next/link'
import { ArrowRight, Columns3, PanelBottomOpen, Sigma } from '@/components/ui/solar-icons'
import {
  Alert,
  Badge,
  Button,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
  EmptyState,
  FadeIn,
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
  Spinner,
  Stack,
  Tabs,
  TabsList,
  TabsTrigger,
  Text,
  ToggleGroup,
} from '@/components/ui'
import { DayNavigator, EnergyTimeSeriesChart } from '@/components/charts/energy-time-series-chart'
import type { EnergyTimeSeriesView } from '@/components/charts/energy-time-series-link'
import { forecastSeries } from '@/components/charts/forecast-series'
import { getExperimentResults, type ExperimentResults, type ForecastWindow } from '@/lib/api/experiments'
import type { ForecastMetric, ForecastTaskRun } from '@/lib/api/forecast-tasks'
import { formatNumber } from '@/lib/formatters'
import { RowsTable } from './results/forecast-data-card'
import { KpiStrip } from './results/kpi-strip'
import {
  FORECAST_METRICS,
  computeSeasonalNaiveBaseline,
  computeSkillScores,
  forecastColumns,
  meanAbsActual,
  normalizeForecastRows,
  pointsFromRows,
  scoreSteps,
  seasonalNaiveLabel,
  type ForecastDataRow,
  type ForecastPoint,
  type MetricMeta,
} from './results/run-data'
import { modelLabel } from './forecast-options'
import { RUNS_FAILED, RunComparison, type RunComparisonProps } from './run-comparison'

/** The four tiles: icon, unit and quality tone from the result page's metric table (WQL is a 0–1 loss). */
const METRICS: { id: ForecastMetric; meta: MetricMeta }[] = [
  { id: 'mae', meta: FORECAST_METRICS.mae },
  { id: 'rmse', meta: FORECAST_METRICS.rmse },
  { id: 'smape', meta: FORECAST_METRICS.smape },
  {
    id: 'wql',
    meta: {
      label: 'WQL',
      sub: 'Weighted quantile loss',
      icon: Sigma,
      format: (v) => formatNumber(v, 3),
      tone: (v) => (v <= 0.1 ? 'success' : v <= 0.2 ? 'warning' : 'danger'),
    },
  },
]
const ACTIVE = new Set(['queued', 'running', 'pending'])

/**
 * The run's issued forecasts. Runs from before issue windows existed only have scored rows: each calendar
 * day of them is one window (a day-ahead forecast issued at its start).
 */
function forecastWindowsOf(saved: ForecastWindow[] | undefined, rows: ForecastDataRow[]): ForecastWindow[] {
  if (saved && saved.length > 0) return saved
  const byDay = new Map<string, ForecastWindow>()
  for (const row of rows) {
    const day = row.timestamp.slice(0, 10)
    let window = byDay.get(day)
    if (!window) {
      window = { day, issued_at: `${day}T00:00:00`, horizon_hours: 24, rows: [] }
      byDay.set(day, window)
    }
    window.rows.push({
      timestamp: row.timestamp,
      forecasted: Number(row.forecasted),
      p10: typeof row.p10 === 'number' ? row.p10 : null,
      p90: typeof row.p90 === 'number' ? row.p90 : null,
      actual: typeof row.actual === 'number' ? row.actual : null,
      scored: true,
    })
  }
  return [...byDay.values()]
}

type LatestRunCardProps = RunComparisonProps & {
  token: string
  unit: string
}

/**
 * The newest run of the task's forecast type: its four metrics and its forecast against actuals, over the
 * whole test range (All days) or one issued day (◀ day ▶). The metrics are scored over what is shown.
 * A bottom panel compares every run and, on request, shows a run's result rows.
 */
export function LatestRunCard({ token, unit, ...comparison }: LatestRunCardProps) {
  const { taskId, runs, forecastType } = comparison
  const latest = useMemo(
    () =>
      runs
        .filter((run) => (run.forecast_type ?? forecastType) === forecastType)
        .reduce<ForecastTaskRun | null>((best, run) => (best == null || run.experiment_id > best.experiment_id ? run : best), null),
    [runs, forecastType],
  )
  const [panelOpen, setPanelOpen] = useState(false)
  // Finished runs of this type, newest first: one tab each in the result-data panel.
  const finishedRuns = useMemo(
    () =>
      runs
        .filter((run) => run.status === 'completed' && (run.forecast_type ?? forecastType) === forecastType)
        .sort((a, b) => b.experiment_id - a.experiment_id),
    [runs, forecastType],
  )

  // Results of the latest run once it has finished; keyed so a newer run or a status change refetches.
  const resultKey = latest && latest.status === 'completed' ? latest.experiment_id : null
  const [loaded, setLoaded] = useState<{ id: number; results: ExperimentResults | null; error: string | null } | null>(null)
  useEffect(() => {
    if (resultKey == null || !token) return
    let live = true
    getExperimentResults(resultKey, token)
      .then((results) => live && setLoaded({ id: resultKey, results, error: null }))
      .catch((err: unknown) => live && setLoaded({ id: resultKey, results: null, error: err instanceof Error ? err.message : 'Results unavailable.' }))
    return () => {
      live = false
    }
  }, [resultKey, token])
  const results = loaded?.id === resultKey ? loaded.results : null
  const resultError = loaded?.id === resultKey ? loaded.error : null

  const rows = useMemo(() => normalizeForecastRows(results?.forecastRows), [results])
  const points = useMemo(() => pointsFromRows(rows), [rows])
  const scale = useMemo(() => meanAbsActual(points), [points])
  const windows = useMemo(() => forecastWindowsOf(results?.forecastWindows, rows), [results, rows])
  // All days = every scored step of the test range; Day = one issued forecast, the last one first.
  const [view, setView] = useState<EnergyTimeSeriesView>('year')
  const [picked, setPicked] = useState<{ key: number | null; index: number } | null>(null)
  const dayIndex = picked?.key === resultKey ? picked.index : windows.length - 1
  const current = windows[dayIndex] ?? null
  const horizonHours = current?.horizon_hours ?? latest?.horizon_hours ?? null
  const shown = useMemo(() => {
    if (view === 'day') return current?.rows ?? []
    // Overlapping windows share timestamps; each step is scored once, in time order.
    const byTime = new Map<string, ForecastWindow['rows'][number]>()
    for (const w of windows) for (const r of w.rows) if (r.scored && !byTime.has(r.timestamp)) byTime.set(r.timestamp, r)
    return [...byTime.values()].sort((a, b) => a.timestamp.localeCompare(b.timestamp))
  }, [view, current, windows])
  const shownScoredPoints = useMemo<ForecastPoint[]>(
    () =>
      shown
        .filter((r) => r.scored && typeof r.actual === 'number')
        .map((r, index) => ({
          t: r.timestamp,
          day: Math.floor(index / 24) + 1,
          actual: r.actual as number,
          forecasted: r.forecasted,
        })),
    [shown],
  )
  const shownMetrics = useMemo(
    () =>
      scoreSteps(
        shown
          .filter((r) => r.scored && typeof r.actual === 'number')
          .map((r) => ({ actual: r.actual as number, forecasted: r.forecasted, p10: r.p10, p90: r.p90 })),
      ),
    [shown],
  )
  const seasonalBaseline = useMemo(
    () => computeSeasonalNaiveBaseline(shownScoredPoints.length > 0 ? shownScoredPoints : points),
    [shownScoredPoints, points],
  )
  const skillScores = useMemo(() => {
    if (!seasonalBaseline) return null
    const modelMetrics = shown.length > 0 ? shownMetrics : ((latest?.metrics ?? {}) as Record<string, number>)
    return computeSkillScores(modelMetrics, seasonalBaseline.metrics)
  }, [latest?.metrics, seasonalBaseline, shown.length, shownMetrics])
  const fullSeasonalBaseline = useMemo(() => computeSeasonalNaiveBaseline(points), [points])
  const chart = useMemo(() => {
    const lead = view === 'day' ? shown.findIndex((r) => r.scored) : 0
    return {
      labels: shown.map((r) => r.timestamp.slice(0, 16).replace('T', ' ')),
      // The steps before day D (40 h forecasts issued at 09:00 D−1) are drawn but not scored.
      highlights: lead > 0 ? [{ from: 0, to: lead - 1, label: 'D−1 · not scored', color: 'var(--status-gray)', opacity: 0.2, labelPosition: 'insideTopLeft' as const }] : [],
      series: forecastSeries({
        actual: shown.map((r) => r.actual),
        forecast: shown.map((r) => r.forecasted),
        lower: shown.some((r) => r.p10 != null) ? shown.map((r) => r.p10) : [],
        upper: shown.some((r) => r.p90 != null) ? shown.map((r) => r.p90) : [],
        unit,
        error: true,
      }),
    }
  }, [shown, view, unit])

  const active = latest != null && ACTIVE.has(latest.status)
  const label = latest ? (latest.model_id === 'auto' && latest.chosen_model_id ? `Auto → ${modelLabel(latest.chosen_model_id)}` : latest.model_label) : ''

  return (
    <Card as="section">
      <CardHeader
        action={
          <Button variant="ghost" size="sm" className="gap-1.5" disabled={runs.length === 0 && !comparison.scheduled} onClick={() => setPanelOpen(true)}>
            <PanelBottomOpen className="size-4" aria-hidden="true" />
            Compare runs
          </Button>
        }
      >
        <CardTitle className="flex items-center gap-2">
          5. Result{latest ? <Text as="span" weight="semibold">(#{latest.experiment_id})</Text> : null}
          {latest && (
            <Badge variant="neutral" size="sm">
              Latest
            </Badge>
          )}
          {horizonHours != null && (
            <Badge variant="info" size="sm" title={horizonHours > 25 ? `Issued ${horizonHours - 25} h before day D; that part is greyed and not scored` : 'Issued at the start of day D'}>
              {horizonHours} h
            </Badge>
          )}
        </CardTitle>
        <CardDescription>Metrics and forecast of the newest run; every run is in Compare runs.</CardDescription>
      </CardHeader>
      <CardContent>
        {!latest ? (
          comparison.runsFailed && runs.length === 0 ? (
            <Alert variant="danger" description={RUNS_FAILED} />
          ) : (
            <EmptyState variant="dashed" size="compact" icon={<Columns3 />} description="Press Run forecast: the newest run shows here with its metrics and forecast." />
          )
        ) : active ? (
          <div role="status" className="flex items-center gap-4">
            <Spinner variant="matrix" size="md" ariaLabel={`Run ${latest.experiment_id} in progress`} />
            <Stack gap={0.5}>
              <Text size="sm" weight="medium">
                Run #{latest.experiment_id} is {latest.status}
                {latest.status === 'running' && latest.progress_pct != null ? ` · ${Math.round(latest.progress_pct)}%` : '…'}
              </Text>
              <Text size="xs" tone="muted">Metrics and the forecast appear here when it finishes.</Text>
            </Stack>
          </div>
        ) : latest.status === 'failed' ? (
          <Stack direction="row" align="center" gap={2}>
            <Badge status="failed" size="sm">Failed</Badge>
            <Text size="sm" tone="muted">{latest.error_message ?? 'The run stopped with an error.'}</Text>
          </Stack>
        ) : (
          <Stack gap={4}>
            {/* What produced this result: the model (auto names its winner) and its effective settings. */}
            <Alert
              variant="info"
              size="compact"
              description={
                <>
                  <Text as="span" weight="medium">{label}</Text>
                  {latest.settings ? <Text as="span" tone="soft"> · {latest.settings}</Text> : null}
                </>
              }
            />
            {/* All days / ◀ day ▶: the metric tiles below are scored over the span the chart shows. */}
            {windows.length > 0 && (
              <Stack direction="row" align="center" justify="between" gap={3}>
                <Text size="xs" tone="muted">
                  {view === 'day'
                    ? `Scored on ${current?.day ?? ''} · forecast issued ${current?.issued_at.slice(0, 16).replace('T', ' ') ?? ''}`
                    : `Scored on the whole test range · ${windows.length} day${windows.length === 1 ? '' : 's'}`}
                </Text>
                <DayNavigator
                  day={dayIndex}
                  dayCount={windows.length}
                  onDayChange={(index) => setPicked({ key: resultKey, index })}
                  view={view}
                  onViewChange={setView}
                  // The first issued day: turns the day title into a calendar (windows are one per day).
                  startDate={windows[0] ? new Date(`${windows[0].day}T00:00:00`) : undefined}
                  dayTitle={
                    current
                      ? new Date(`${current.day}T00:00:00`).toLocaleDateString('en-GB', { weekday: 'short', day: '2-digit', month: 'short', year: 'numeric' })
                      : ''
                  }
                  rangeLabel="All days"
                />
              </Stack>
            )}
            <KpiStrip
              className="border-y border-(--border-subtle)"
              skillScores={skillScores}
              baselineLabel={seasonalBaseline ? seasonalNaiveLabel(seasonalBaseline.lagSteps) : undefined}
              unit={unit}
              items={METRICS.map(({ id, meta }) => {
                // Scored over the shown span once the forecast rows are in; the run's own metrics until then.
                const value = shown.length > 0 ? shownMetrics[id] : latest.metrics?.[id]
                const known = typeof value === 'number' && Number.isFinite(value)
                return {
                  label: meta.label,
                  value: known ? meta.format(value) : '—',
                  unit: meta.unit === 'target' ? unit : meta.unit,
                  icon: meta.icon,
                  tone: known ? meta.tone(value, scale) : 'default',
                }
              })}
            />
            {resultError ? (
              <Text size="sm" tone="danger" role="alert">{resultError}</Text>
            ) : rows.length === 0 ? (
              <Stack direction="row" align="center" gap={2}>
                <Spinner size="sm" ariaLabel="Loading the forecast" />
                <Text size="sm" tone="muted">Loading the forecast…</Text>
              </Stack>
            ) : (
              <EnergyTimeSeriesChart
                labels={chart.labels}
                series={chart.series}
                highlights={chart.highlights}
                height={260}
                className="rounded-none border-0 bg-transparent p-0"
              />
            )}
            {taskId != null && (
              <Button asChild variant="ghost" size="sm" className="gap-1.5 self-start">
                <Link href={`/forecasting/${taskId}/result/${latest.experiment_id}`}>
                  Open full result
                  <ArrowRight className="size-3.5" aria-hidden="true" />
                </Link>
              </Button>
            )}
          </Stack>
        )}
      </CardContent>

      {/* One panel for every run: the comparison first, a run's forecast rows on request. */}
      <Sheet open={panelOpen} onOpenChange={setPanelOpen}>
        <SheetContent side="bottom" className="flex h-[50dvh] flex-col">
          <RunsPanelBody
            comparison={{
              ...comparison,
              baselineMetrics: comparison.baselineMetrics ?? fullSeasonalBaseline?.metrics ?? null,
              baselineLabel:
                comparison.baselineLabel ??
                (fullSeasonalBaseline ? seasonalNaiveLabel(fullSeasonalBaseline.lagSteps) : undefined),
            }}
            finishedRuns={finishedRuns}
            initialRunId={latest?.status === 'completed' ? latest.experiment_id : (finishedRuns[0]?.experiment_id ?? null)}
            token={token}
          />
        </SheetContent>
      </Sheet>
    </Card>
  )
}

/** Body of the runs panel: the comparison table, or (toggle) the forecast rows of one run per tab. */
function RunsPanelBody({
  comparison,
  finishedRuns,
  initialRunId,
  token,
}: {
  comparison: RunComparisonProps
  finishedRuns: ForecastTaskRun[]
  initialRunId: number | null
  token: string
}) {
  const [view, setView] = useState<'metrics' | 'data'>('metrics')
  const [selected, setSelected] = useState<number | null>(initialRunId)
  const [cache, setCache] = useState<Record<number, { results: ExperimentResults | null; error: string | null }>>({})
  const entry = selected != null ? cache[selected] : undefined
  useEffect(() => {
    if (view !== 'data' || selected == null || entry || !token) return
    let live = true
    getExperimentResults(selected, token)
      .then((results) => live && setCache((prev) => ({ ...prev, [selected]: { results, error: null } })))
      .catch((err: unknown) =>
        live && setCache((prev) => ({ ...prev, [selected]: { results: null, error: err instanceof Error ? err.message : 'Results unavailable.' } })),
      )
    return () => {
      live = false
    }
  }, [view, selected, entry, token])
  const rows = useMemo(() => normalizeForecastRows(entry?.results?.forecastRows), [entry])
  const columns = useMemo(() => forecastColumns(rows), [rows])

  return (
    <div className="mx-auto flex min-h-0 w-full max-w-5xl flex-1 flex-col gap-4">
      <SheetHeader className="flex-row items-start justify-between gap-4 space-y-0 pr-10 text-left">
        <div className="flex flex-col gap-1">
          <SheetTitle>Run comparison</SheetTitle>
          <SheetDescription>
            {view === 'metrics' ? (
              'Lower is better · the best value of each metric is highlighted.'
            ) : entry?.results ? (
              `${formatNumber(rows.length)} rows × ${formatNumber(columns.length)} columns`
            ) : (
              'Forecast rows of each finished run.'
            )}
          </SheetDescription>
        </div>
        <ToggleGroup
          aria-label="Panel view"
          value={view}
          onChange={(next) => next && setView(next)}
          options={[
            { value: 'metrics', label: 'Metrics' },
            { value: 'data', label: 'Result data' },
          ]}
        />
      </SheetHeader>

      {/* Both views share the panel's fixed height; the picked one fades in from its side. */}
      <div className="relative min-h-0 flex-1 overflow-hidden">
        <FadeIn key={view} direction={view === 'data' ? 'right' : 'left'} duration={0.22} className="flex h-full min-h-0 flex-col">
            {view === 'metrics' ? (
              <div className="min-h-0 flex-1 overflow-y-auto">
                <RunComparison {...comparison} />
              </div>
            ) : (
              <Tabs value={selected != null ? String(selected) : undefined} onValueChange={(v) => setSelected(Number(v))} className="flex min-h-0 flex-1 flex-col">
                <TabsList className="max-w-full shrink-0 self-start overflow-x-auto">
                  {finishedRuns.map((run) => (
                    <TabsTrigger key={run.experiment_id} value={String(run.experiment_id)} title={run.model_label}>
                      <Text as="span" mono size="xs">#{run.experiment_id}</Text>
                    </TabsTrigger>
                  ))}
                </TabsList>
                <div className="flex min-h-0 flex-1 flex-col pt-3">
                  {finishedRuns.length === 0 ? (
                    <Text size="sm" tone="muted">No finished run yet.</Text>
                  ) : entry?.error ? (
                    <Text size="sm" tone="danger" role="alert">{entry.error}</Text>
                  ) : !entry ? (
                    <Stack direction="row" align="center" gap={2}>
                      <Spinner size="sm" ariaLabel="Loading result rows" />
                      <Text size="sm" tone="muted">Loading rows…</Text>
                    </Stack>
                  ) : (
                    <RowsTable rows={rows} columns={columns} framed maxHeightClassName="max-h-none min-h-0 flex-1" />
                  )}
                </div>
              </Tabs>
            )}
        </FadeIn>
      </div>
    </div>
  )
}
