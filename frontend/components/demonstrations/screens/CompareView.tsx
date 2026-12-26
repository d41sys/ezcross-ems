'use client'

/**
 * Optimization — Screen D: Compare runs.
 *
 * Clean, unshadowed comparison interface with responsive, scalable load overlay chart.
 * Chip toggling over completed runs; best-per-metric highlighting;
 * real load-profile overlay; savings decomposed from metric deltas.
 */

import { useEffect, useMemo, useRef, useState } from 'react'
import Link from 'next/link'
import { useSearchParams } from 'next/navigation'
import { AlertCircle, Check, GitCompareArrows } from '@/components/ui/solar-icons'

import {
  Alert,
  Badge,
  Button,
  Card,
  CardContent,
  CardHeader,
  CardTitle,
  EmptyState,
  Skeleton,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
  Text,
  PageHeader,
} from '@/components/ui'
import { computeBaselineDelta } from '@/components/charts/comparison-kpi-table'
import { cn } from '@/lib/utils'
import { formatCurrency, formatNumber, formatPercent } from '@/lib/formatters'
import { DashboardPageShell } from '@/components/layout'
import { useExperimentsV2 } from '../store'
import { useDemoRuns, type DemoRun } from '../shared/useDemoData'
import { LiveOverlayChart } from '../charts'
import { WaterfallRow } from '../shared/ui'
import { getExperiment, type Experiment } from '@/lib/api/experiments'

const SERIES = [
  'var(--series-cat-1)',
  'var(--series-cat-2)',
  'var(--series-cat-3)',
  'var(--series-cat-4)',
  'var(--series-cat-5)',
  'var(--series-cat-6)',
  'var(--series-cat-7)',
  'var(--series-cat-8)',
  'var(--series-cat-9)',
  'var(--series-cat-10)',
]

function seriesColor(id: number, selected: number[]): string {
  const idx = selected.indexOf(id)
  return SERIES[((idx % SERIES.length) + SERIES.length) % SERIES.length]
}

interface MetricDef {
  key: string
  label: string
  unit?: string
  digits?: number
  get: (r: DemoRun) => number | null
  lowerIsBetter: boolean
  fmt: (v: number) => string
}

const pct = (v: number) => formatPercent(v, 1)
const kwh = (v: number) => `${formatNumber(v, 1)} kWh`
const kw = (v: number) => `${formatNumber(v, 1)} kW`

/** The first of these metrics that the run reported: engines name the same share differently. */
const reported = (run: DemoRun, ...keys: string[]): number | null => {
  const metrics = run.experiment.results?.metrics
  for (const key of keys) if (metrics?.[key] != null) return metrics[key]
  return null
}

const METRICS: MetricDef[] = [
  { key: 'cost_saving', label: 'Cost saving vs no-battery baseline', unit: '€', digits: 2, get: (r) => reported(r, 'cost_saving'), lowerIsBetter: false, fmt: formatCurrency },
  { key: 'self_sufficiency_pct', label: 'Self-sufficiency', unit: '%', digits: 1, get: (r) => reported(r, 'self_sufficiency_pct', 'self_suff'), lowerIsBetter: false, fmt: pct },
  { key: 'peak_reduction_pct', label: 'Peak reduction', unit: '%', digits: 1, get: (r) => reported(r, 'peak_reduction_pct', 'peak_reduction'), lowerIsBetter: false, fmt: pct },
  { key: 'aggregator_margin_eur', label: 'Aggregator margin €/day', unit: '€', digits: 2, get: (r) => reported(r, 'aggregator_margin_eur'), lowerIsBetter: false, fmt: formatCurrency },
  { key: 'grid_import_kwh', label: 'Grid import', unit: 'kWh', digits: 1, get: (r) => reported(r, 'grid_import_kwh'), lowerIsBetter: true, fmt: kwh },
  { key: 'peak_import_kw', label: 'Peak import', unit: 'kW', digits: 1, get: (r) => reported(r, 'peak_import_kw'), lowerIsBetter: true, fmt: kw },
]

export function CompareView({ token }: { token: string }) {
  const searchParams = useSearchParams()
  const compareSel = useExperimentsV2((s) => s.compareSel)
  const setCompareSel = useExperimentsV2((s) => s.setCompareSel)
  const toggleCompare = useExperimentsV2((s) => s.toggleCompare)
  const { runs, loading, error, reload } = useDemoRuns(token)
  // Nothing loaded is not the same as nothing there.
  const loadFailed = Boolean(error) && runs.length === 0
  const [detailsMap, setDetailsMap] = useState<Record<number, Experiment>>({})
  const [failedIds, setFailedIds] = useState<number[]>([])
  const [detailError, setDetailError] = useState<string | null>(null)
  const [retryCount, setRetryCount] = useState(0)
  const [baselineId, setBaselineId] = useState<number | null>(null)
  const detailsMapRef = useRef<Record<number, Experiment>>({})
  const attemptedRef = useRef<Set<string>>(new Set())
  const appliedUrlRunsRef = useRef<string | null>(null)

  const runsParam = searchParams?.get('runs') ?? null
  useEffect(() => {
    if (!runsParam || appliedUrlRunsRef.current === runsParam) return
    const parsed = runsParam
      .split(',')
      .map((s) => Number.parseInt(s.trim().replace(/^EXP-/i, ''), 10))
      .filter((id) => Number.isFinite(id) && id > 0)
    if (parsed.length > 0) {
      appliedUrlRunsRef.current = runsParam
      setCompareSel([...new Set(parsed)])
    }
  }, [runsParam, setCompareSel])

  useEffect(() => {
    if (!token || compareSel.length === 0) return
    const missing = compareSel.filter(
      (id) => !detailsMapRef.current[id] && !attemptedRef.current.has(`${token}:${id}`),
    )
    if (missing.length === 0) return
    for (const id of missing) attemptedRef.current.add(`${token}:${id}`)
    let alive = true
    Promise.allSettled(missing.map((id) => getExperiment(id, token)))
      .then((settled) => {
        if (!alive) return
        const loaded: Experiment[] = []
        const failed: number[] = []
        settled.forEach((outcome, idx) => {
          if (outcome.status === 'fulfilled' && outcome.value) {
            loaded.push(outcome.value)
          } else {
            failed.push(missing[idx])
          }
        })
        if (loaded.length > 0) {
          setDetailsMap((prev) => {
            const next = { ...prev }
            for (const exp of loaded) next[exp.id] = exp
            detailsMapRef.current = next
            return next
          })
        }
        if (failed.length > 0) {
          setFailedIds((prev) => [...new Set([...prev, ...failed])])
          setDetailError(
            `Could not load detailed results for ${failed.map((id) => `EXP-${id}`).join(', ')}. Showing available summary metrics.`,
          )
        } else if (loaded.length > 0) {
          setFailedIds((prev) => {
            const remaining = prev.filter((id) => !loaded.some((exp) => exp.id === id))
            if (remaining.length === 0) setDetailError(null)
            return remaining
          })
        }
      })
    return () => {
      alive = false
    }
  }, [compareSel, token, retryCount])

  const handleRetryDetails = () => {
    for (const id of failedIds) {
      attemptedRef.current.delete(`${token}:${id}`)
    }
    setFailedIds([])
    setDetailError(null)
    setRetryCount((count) => count + 1)
  }

  if (loading) {
    return (
      <DashboardPageShell aria-busy="true">
        <PageHeader loading back={{ href: '/optimization', label: 'Optimization' }} />
        <Skeleton className="h-24 rounded-token-lg" />
        <Skeleton className="h-72 rounded-token-lg" />
      </DashboardPageShell>
    )
  }

  const selected = runs
    .filter((r) => compareSel.includes(r.id))
    .map((r) => {
      const detail = detailsMap[r.id]
      if (!detail) return r
      return {
        ...r,
        experiment: detail,
      }
    })
    .filter((r) => r.experiment.results)

  const effectiveBaselineId =
    baselineId != null && selected.some((r) => r.id === baselineId)
      ? baselineId
      : (selected[0]?.id ?? null)
  const baselineIndex =
    selected.length >= 2 && effectiveBaselineId != null
      ? selected.findIndex((r) => r.id === effectiveBaselineId)
      : -1
  const activeFailedIds = failedIds.filter((id) => compareSel.includes(id))

  return (
    <DashboardPageShell className="compare-view">
      <PageHeader
        title="Compare runs"
        description="Toggle completed runs to add or remove them from the comparison."
        back={{ href: '/optimization', label: 'Optimization' }}
      />

      <div className="flex flex-col gap-4">
        {/* 1. Runs to compare — pill chips */}
        <Card className="flex flex-col gap-2 p-5">
          <CardTitle>Runs to compare</CardTitle>
          <div className="flex flex-wrap gap-2" role="group" aria-label="Toggle runs in comparison">
            {runs
              .filter((r) => r.experiment.results)
              .map((run) => {
                const on = compareSel.includes(run.id)
                const color = on ? seriesColor(run.id, compareSel) : undefined
                return (
                  <Button
                    key={run.id}
                    variant="outline"
                    size="sm"
                    aria-pressed={on}
                    onClick={() => {
                      if (compareSel.length <= 1 && compareSel.includes(run.id)) return
                      toggleCompare(run.id)
                    }}
                    title={run.name}
                    className={cn('max-w-full', !on && 'border-transparent bg-(--surface-subtle) text-(--text-soft)')}
                    style={
                      on
                        ? {
                            borderColor: 'transparent',
                            background: `color-mix(in srgb, ${color} 12%, transparent)`,
                            color: 'var(--text-default)',
                          }
                        : undefined
                    }
                  >
                    <span
                      aria-hidden="true"
                      className="size-2 shrink-0 rounded-full transition-[background-color,opacity] duration-150"
                      style={{
                        background: on ? color : 'var(--border-strong)',
                        opacity: on ? 1 : 0.55,
                      }}
                    />
                    <span className="flex min-w-0">
                      <span className="truncate">{run.name}</span>
                      <span className="shrink-0 whitespace-pre"> · EXP-{run.id}</span>
                    </span>
                  </Button>
                )
              })}
            {loadFailed ? (
              <EmptyState
                size="compact"
                className="w-full"
                icon={<AlertCircle />}
                title="Runs could not be loaded"
                description="Your runs are not lost. Try again in a moment."
                action={<Button type="button" size="sm" variant="outline" onClick={reload}>Try again</Button>}
              />
            ) : runs.filter((r) => r.experiment.results).length === 0 && (
              <EmptyState
                size="compact"
                className="w-full"
                icon={<GitCompareArrows className="size-4" />}
                title="No completed runs to compare yet."
                action={
                  <Button asChild size="sm">
                    <Link href="/optimization/new">New optimization run</Link>
                  </Button>
                }
              />
            )}
          </div>
        </Card>

        {activeFailedIds.length > 0 && detailError && (
          <Alert
            variant="warning"
            title="Some run details could not be loaded"
            description={detailError}
            action={
              <Button type="button" size="sm" variant="outline" onClick={handleRetryDetails}>
                Retry
              </Button>
            }
          />
        )}

        {/* 2. Comparison table */}
        {selected.length > 0 && (
          <Table framed>
            <TableHeader>
              <TableRow>
                <TableHead>Metric</TableHead>
                {selected.map((r, idx) => {
                  const isBaseline = baselineIndex >= 0 && idx === baselineIndex
                  return (
                    <TableHead key={r.id} numeric className="py-2">
                      <div className="flex flex-col items-end gap-1">
                        <span className="flex items-center gap-1.5">
                          <span
                            aria-hidden="true"
                            className="size-2 shrink-0 rounded-full"
                            style={{ background: seriesColor(r.id, compareSel) }}
                          />
                          <span className="flex">
                            <span className="max-w-64 truncate max-sm:max-w-28" title={r.name}>{r.name}</span>
                            <span className="whitespace-pre"> · EXP-{r.id}</span>
                          </span>
                        </span>
                        {selected.length >= 2 && (
                          isBaseline ? (
                            <Badge variant="neutral" size="sm">
                              Baseline
                            </Badge>
                          ) : (
                            <Button
                              type="button"
                              variant="ghost"
                              size="sm"
                              className="h-5 px-1.5 text-2xs font-normal"
                              onClick={() => setBaselineId(r.id)}
                              aria-label={`Set baseline: ${r.name} · EXP-${r.id}`}
                            >
                              Set baseline
                            </Button>
                          )
                        )}
                      </div>
                    </TableHead>
                  )
                })}
              </TableRow>
            </TableHeader>
            <TableBody>
              {METRICS.map((m) => {
                const vals = selected.map(m.get)
                const numeric = vals.filter((v): v is number => v != null)
                const hasSpread = new Set(numeric).size > 1
                const best = hasSpread
                  ? (m.lowerIsBetter ? Math.min(...numeric) : Math.max(...numeric))
                  : null
                const baselineVal = baselineIndex >= 0 ? vals[baselineIndex] : null
                return (
                  <TableRow key={m.key}>
                    {/* On a phone the name wraps, so the first run is in view without scrolling. */}
                    <TableCell className="max-sm:max-w-28 max-sm:whitespace-normal">{m.label}</TableCell>
                    {selected.map((r, i) => {
                      const v = vals[i]
                      const isBest = v != null && best != null && v === best
                      const delta =
                        baselineIndex >= 0 && i !== baselineIndex
                          ? computeBaselineDelta(
                              v,
                              baselineVal,
                              m.lowerIsBetter ? 'lower' : 'higher',
                              m.unit,
                              m.digits ?? 1,
                            )
                          : null
                      return (
                        <TableCell key={r.id} numeric>
                          {v == null ? (
                            '—'
                          ) : (
                            <div className="flex flex-col items-end gap-0.5">
                              {isBest ? (
                                <Badge variant="success" size="sm" icon={Check}>
                                  <Text as="span" mono>{m.fmt(v)}</Text>
                                </Badge>
                              ) : (
                                <span>{m.fmt(v)}</span>
                              )}
                              {delta && (
                                <Text
                                  as="div"
                                  mono
                                  size="xs"
                                  tone={
                                    delta.tone === 'success'
                                      ? 'success'
                                      : delta.tone === 'danger'
                                        ? 'danger'
                                        : 'muted'
                                  }
                                  data-testid={`compare-delta-${m.key}-${r.id}`}
                                >
                                  Δ {delta.formatted}
                                </Text>
                              )}
                            </div>
                          )}
                        </TableCell>
                      )
                    })}
                  </TableRow>
                )
              })}
            </TableBody>
          </Table>
        )}

        {/* 3. Load profile overlay — scalable chart */}
        {selected.length > 0 && (
          <LoadProfileOverlayCard
            selected={selected}
            compareSel={compareSel}
            loading={compareSel.some((id) => !detailsMap[id] && !failedIds.includes(id))}
          />
        )}

        {/* 4. Savings waterfall */}
        {selected.length > 1 && <SavingsWaterfall selected={selected} />}
      </div>
    </DashboardPageShell>
  )
}

/** Extracts hourly/step load time-series from aggregatorChartData or chartData. */
function extractLoadSeries(results: Experiment['results']): { times: string[]; values: number[] } {
  const agg = results?.aggregatorChartData ?? []
  const raw = (agg.length > 0 ? agg : (results?.chartData ?? [])) as Array<Record<string, unknown>>
  const times: string[] = []
  const values: number[] = []
  for (let i = 0; i < raw.length; i++) {
    const row = raw[i]
    const netLoad = typeof row.netLoad === 'number' && Number.isFinite(row.netLoad) ? row.netLoad : null
    const subImp = typeof row.substationImport === 'number' && Number.isFinite(row.substationImport) ? row.substationImport : null
    const subExp = typeof row.substationExport === 'number' && Number.isFinite(row.substationExport) ? row.substationExport : null
    const gridImp = typeof row.gridImport === 'number' && Number.isFinite(row.gridImport) ? row.gridImport : null
    const gridExp = typeof row.gridExport === 'number' && Number.isFinite(row.gridExport) ? row.gridExport : null
    const demand = typeof row.demand === 'number' && Number.isFinite(row.demand) ? row.demand : null

    const value =
      netLoad ??
      (subImp != null ? subImp - (subExp ?? 0) : null) ??
      (gridImp != null ? gridImp - (gridExp ?? 0) : null) ??
      demand
    if (value == null) continue
    times.push(typeof row.t === 'string' && row.t ? row.t : `t${i}`)
    values.push(value)
  }
  return { times, values }
}

function LoadProfileOverlayCard({
  selected,
  compareSel,
  loading,
}: {
  selected: DemoRun[]
  compareSel: number[]
  loading: boolean
}) {
  const extracted = useMemo(
    () =>
      selected.map((r) => ({
        run: r,
        series: extractLoadSeries(r.experiment.results),
      })),
    [selected],
  )
  const withData = extracted.filter((e) => e.series.values.length > 0)
  const times = withData[0]?.series.times ?? []

  return (
    <Card>
      <CardHeader className="pb-3">
        <CardTitle>Load profile · selected runs</CardTitle>
      </CardHeader>
      <CardContent>
        <div className="w-full min-w-0">
          {loading ? (
            <Skeleton className="h-[280px] w-full rounded-md" aria-label="Loading load profile chart" />
          ) : withData.length === 0 ? (
            <EmptyState
              size="compact"
              variant="dashed"
              className="h-[200px]"
              icon={<GitCompareArrows className="size-4" />}
              title="No time-series load profile recorded for these runs"
            />
          ) : (
            <LiveOverlayChart
              height={280}
              ariaLabel="Substation net load of selected runs"
              times={times}
              lines={withData.map(({ run, series }) => ({
                values: series.values,
                name: `${run.name} · EXP-${run.id}`,
                color: seriesColor(run.id, compareSel),
              }))}
            />
          )}
        </div>
      </CardContent>
    </Card>
  )
}

/** Best-run cost saving decomposed against each other run's metrics. */
function SavingsWaterfall({ selected }: { selected: DemoRun[] }) {
  const bySaving = [...selected].sort(
    (a, b) => (b.experiment.results?.metrics.cost_saving ?? 0) - (a.experiment.results?.metrics.cost_saving ?? 0),
  )
  const bestRun = bySaving[0]
  const baselineRun = bySaving[bySaving.length - 1]
  if (!bestRun || !baselineRun || bestRun.id === baselineRun.id) return null

  const bestImport = reported(bestRun, 'grid_import_kwh')
  const baseImport = reported(baselineRun, 'grid_import_kwh')
  const bestPeak = reported(bestRun, 'peak_import_kw')
  const basePeak = reported(baselineRun, 'peak_import_kw')
  const totalMax = Math.max(baseImport ?? 0, bestImport ?? 0, 1e-9)

  // Only what both runs reported: a missing value is not a saving of 0.
  const importRows = bestImport == null || baseImport == null ? [] : [
    {
      label: `Baseline import · EXP-${baselineRun.id}`,
      val: formatNumber(baseImport, 1),
      l: '0%',
      w: `${(baseImport / totalMax) * 100}%`,
      c: 'var(--text-muted)',
      tc: 'var(--text-default)',
    },
    {
      label: `Optimised import · EXP-${bestRun.id}`,
      val: formatNumber(bestImport, 1),
      l: '0%',
      w: `${(bestImport / totalMax) * 100}%`,
      c: 'var(--interactive-primary-bg)',
      tc: 'var(--text-default)',
    },
    {
      label: 'Import reduction',
      val: `${formatNumber(baseImport - bestImport, 1)} kWh`,
      l: `${(bestImport / totalMax) * 100}%`,
      w: `${Math.max(0, ((baseImport - bestImport) / totalMax) * 100)}%`,
      c: 'color-mix(in srgb, var(--success-solid) 55%, transparent)',
      tc: 'var(--success-foreground)',
    },
  ]
  const peakRows = bestPeak == null || basePeak == null ? [] : [
    {
      label: 'Peak reduction',
      val: `${formatNumber(basePeak - bestPeak, 1)} kW`,
      l: '0%',
      w: `${Math.min(100, Math.max(2, (Math.abs(basePeak - bestPeak) / Math.max(basePeak, 1e-9)) * 100))}%`,
      c: 'color-mix(in srgb, var(--success-solid) 55%, transparent)',
      tc: 'var(--success-foreground)',
    },
  ]
  const rows = [...importRows, ...peakRows]
  if (rows.length === 0) return null

  return (
    <Card>
      <CardHeader className="pb-3">
        <CardTitle>{`Savings · EXP-${baselineRun.id} → EXP-${bestRun.id}`}</CardTitle>
        <Text size="sm" tone="soft">
          Grid import and peak: baseline run vs the best cost-saving run.
        </Text>
      </CardHeader>
      <CardContent>
        <div className="flex flex-col gap-2.5">
          {rows.map((row) => (
            <WaterfallRow
              key={row.label}
              label={row.label}
              value={row.val}
              l={row.l}
              w={row.w}
              c={row.c}
              tc={row.tc}
              offset
            />
          ))}
        </div>
      </CardContent>
    </Card>
  )
}
