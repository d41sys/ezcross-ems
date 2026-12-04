'use client'

/**
 * Optimization — Screen D: Compare runs.
 *
 * Clean, unshadowed comparison interface with responsive, scalable load overlay chart.
 * Chip toggling over completed runs; best-per-metric highlighting;
 * real load-profile overlay; savings decomposed from metric deltas.
 */

import { useEffect, useState } from 'react'
import { Check, GitCompareArrows } from '@/components/ui/solar-icons'

import {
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
  label: string
  get: (r: DemoRun) => number | null
  lowerIsBetter: boolean
  fmt: (v: number) => string
}

const pct = (v: number) => formatPercent(v, 1)
const kwh = (v: number) => `${formatNumber(v, 1)} kWh`
const kw = (v: number) => `${formatNumber(v, 1)} kW`

const METRICS: MetricDef[] = [
  { label: 'Cost saving vs no-battery baseline', get: (r) => r.experiment.results?.metrics.cost_saving ?? null, lowerIsBetter: false, fmt: formatCurrency },
  { label: 'Self-sufficiency', get: (r) => r.experiment.results?.metrics.self_sufficiency_pct ?? null, lowerIsBetter: false, fmt: pct },
  { label: 'Peak reduction', get: (r) => r.experiment.results?.metrics.peak_reduction_pct ?? null, lowerIsBetter: false, fmt: pct },
  { label: 'Aggregator margin €/day', get: (r) => r.experiment.results?.metrics.aggregator_margin_eur ?? null, lowerIsBetter: false, fmt: formatCurrency },
  { label: 'Grid import', get: (r) => r.experiment.results?.metrics.grid_import_kwh ?? null, lowerIsBetter: true, fmt: kwh },
  { label: 'Peak import', get: (r) => r.experiment.results?.metrics.peak_import_kw ?? null, lowerIsBetter: true, fmt: kw },
]

export function CompareView({ token }: { token: string }) {
  const compareSel = useExperimentsV2((s) => s.compareSel)
  const toggleCompare = useExperimentsV2((s) => s.toggleCompare)
  const { runs, loading } = useDemoRuns(token)
  const [detailsMap, setDetailsMap] = useState<Record<number, Experiment>>({})

  useEffect(() => {
    if (!token || compareSel.length === 0) return
    const missing = compareSel.filter((id) => !detailsMap[id])
    if (missing.length === 0) return
    let alive = true
    Promise.all(missing.map((id) => getExperiment(id, token).catch(() => null)))
      .then((results) => {
        if (!alive) return
        setDetailsMap((prev) => {
          const next = { ...prev }
          for (const exp of results) {
            if (exp) next[exp.id] = exp
          }
          return next
        })
      })
    return () => {
      alive = false
    }
  }, [compareSel, token, detailsMap])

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
                    className={cn(!on && 'border-transparent bg-(--surface-subtle) text-(--text-soft)')}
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
                    {on && (
                      <span aria-hidden="true" className="size-2 rounded-full" style={{ background: color }} />
                    )}
                    {run.name} · EXP-{run.id}
                  </Button>
                )
              })}
            {runs.filter((r) => r.experiment.results).length === 0 && (
              <EmptyState
                size="compact"
                className="w-full"
                icon={<GitCompareArrows className="size-4" />}
                title="No completed runs to compare yet."
              />
            )}
          </div>
        </Card>

        {/* 2. Comparison table */}
        {selected.length > 0 && (
          <Table framed>
            <TableHeader>
              <TableRow>
                <TableHead>Metric</TableHead>
                {selected.map((r) => (
                  <TableHead
                    key={r.id}
                    numeric
                    style={{ color: seriesColor(r.id, compareSel) }}
                  >
                    {r.name} · EXP-{r.id}
                  </TableHead>
                ))}
              </TableRow>
            </TableHeader>
            <TableBody>
              {METRICS.map((m) => {
                const vals = selected.map(m.get)
                const numeric = vals.filter((v): v is number => v != null)
                const best = numeric.length > 1 ? Math.max(...numeric) : null
                return (
                  <TableRow key={m.label}>
                    <TableCell>{m.label}</TableCell>
                    {selected.map((r, i) => {
                      const v = vals[i]
                      const isBest = v != null && best != null && v === best
                      return (
                        <TableCell key={r.id} numeric>
                          {v == null ? (
                            '—'
                          ) : isBest ? (
                            <Badge variant="success" size="sm" icon={Check}>
                              <Text as="span" mono>{m.fmt(v)}</Text>
                            </Badge>
                          ) : (
                            m.fmt(v)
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
          <Card>
            <CardHeader className="pb-3">
              <CardTitle>Load profile · selected runs</CardTitle>
            </CardHeader>
            <CardContent>
              <div className="w-full min-w-0">
                {compareSel.some((id) => !detailsMap[id]) ? (
                  <Skeleton className="h-[280px] w-full rounded-md" aria-label="Loading load profile chart" />
                ) : (
                  <LiveOverlayChart
                    height={280}
                    ariaLabel="Substation net load of selected runs"
                    times={(selected[0]?.experiment.results?.chartData ?? []).map((row) => String(row.t ?? ''))}
                    lines={selected.map((r) => ({
                      values: (r.experiment.results?.chartData ?? []).map((row) => Number(row.substationImport ?? 0)),
                      name: `${r.name} · EXP-${r.id}`,
                      color: seriesColor(r.id, compareSel),
                    }))}
                  />
                )}
              </div>
            </CardContent>
          </Card>
        )}

        {/* 4. Savings waterfall */}
        {selected.length > 1 && <SavingsWaterfall selected={selected} />}
      </div>
    </DashboardPageShell>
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

  const bestImport = bestRun.experiment.results?.metrics.grid_import_kwh ?? 0
  const baseImport = baselineRun.experiment.results?.metrics.grid_import_kwh ?? 0
  const bestPeak = bestRun.experiment.results?.metrics.peak_import_kw ?? 0
  const basePeak = baselineRun.experiment.results?.metrics.peak_import_kw ?? 0
  const totalMax = Math.max(baseImport, bestImport, 1e-9)

  const rows = [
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
    {
      label: 'Peak reduction',
      val: `${formatNumber(basePeak - bestPeak, 1)} kW`,
      l: '0%',
      w: `${Math.min(100, Math.max(2, (Math.abs(basePeak - bestPeak) / Math.max(basePeak, 1e-9)) * 100))}%`,
      c: 'color-mix(in srgb, var(--success-solid) 55%, transparent)',
      tc: 'var(--success-foreground)',
    },
  ]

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
