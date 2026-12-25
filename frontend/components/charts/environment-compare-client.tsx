'use client'

import { useEffect, useMemo, useState } from 'react'
import Link from 'next/link'
import { useSearchParams } from 'next/navigation'
import { useSession } from 'next-auth/react'
import type { EChartsOption } from 'echarts'
import { BarChart3 } from '@/components/ui/solar-icons'

import { ChartCard } from '@/components/charts/chart-card'
import { EChartsBase } from '@/components/charts/echarts-base'
import { ComparisonKpiTable, type ComparisonKpiRow } from '@/components/charts/comparison-kpi-table'
import { useChartTheme } from '@/hooks/use-chart-theme'
import {
  Alert,
  Button,
  Card,
  EmptyState,
  Legend,
  PageHeader,
  Skeleton,
  Text,
  type LegendItem,
} from '@/components/ui'
import { listEnvironmentRuns, type EnvironmentRun } from '@/lib/api'
import { formatDate } from '@/lib/formatters'
import { cn } from '@/lib/utils'
import { BATTERY_RESET_EXPLANATION, batteryWasResetDaily, extractTroefSimResult } from '@/lib/visualization-utils'

const MAX_COMPARE = 3
/** Run colours in selection order; DOM legends use the token, the canvas its resolved value. */
const RUN_TOKENS = ['--info-solid', '--success-solid', '--warning-solid'] as const
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']
const DAYS_IN_MONTH = [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]

const KPI_DEFS: Array<{ key: keyof RunKpis; label: string; unit?: string; better: 'higher' | 'lower'; isRatio?: boolean }> = [
  { key: 'sc', label: 'Self-consumption', unit: '%', better: 'higher', isRatio: true },
  { key: 'ss', label: 'Self-sufficiency', unit: '%', better: 'higher', isRatio: true },
  { key: 'bess', label: 'Battery utilisation', unit: '%', better: 'higher', isRatio: true },
  { key: 'fp', label: 'Battery flexibility', unit: '%', better: 'higher', isRatio: true },
  { key: 'cap', label: 'Battery capacity', unit: 'kWh', better: 'higher' },
  { key: 'cost', label: 'Cost', unit: '€', better: 'lower' },
]

const SERIES_CHARTS: Array<{ key: keyof RunSeries; title: string; description: string }> = [
  { key: 'demand', title: 'Demand', description: 'Monthly consumption' },
  { key: 'pv', title: 'PV generation', description: 'Monthly on-site generation' },
  { key: 'grid_import', title: 'Grid import', description: 'Monthly energy drawn from the grid' },
]

interface EnvironmentCompareClientProps {
  envId: number
}

interface RunKpis {
  sc: number
  ss: number
  bess: number
  fp: number
  cap: number
  cost: number
}

interface RunSeries {
  demand: number[]
  pv: number[]
  grid_import: number[]
}

/** First simulation's result of a TROEF run (runs store one summary per simulation). */
function firstResult(run: EnvironmentRun) {
  return extractTroefSimResult(run.result_summary, Object.keys(run.result_summary ?? {})[0] ?? '')
}

function hourlyToMonthly(hourly: number[]): number[] {
  let hourOffset = 0
  return DAYS_IN_MONTH.map((days) => {
    const total = hourly.slice(hourOffset, hourOffset + days * 24).reduce((sum, value) => sum + value, 0)
    hourOffset += days * 24
    return total
  })
}

export function EnvironmentCompareClient({ envId }: EnvironmentCompareClientProps) {
  const { data: session, status } = useSession()
  const searchParams = useSearchParams()
  const token = session?.user?.accessToken ?? null
  const [runs, setRuns] = useState<EnvironmentRun[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [selectedOverride, setSelectedOverride] = useState<number[] | null>(null)
  const [baselineRunId, setBaselineRunId] = useState<number | null>(null)
  const ct = useChartTheme()
  const runColors = [ct.info, ct.success, ct.warning]

  useEffect(() => {
    if (status !== 'authenticated' || !token) return
    let cancelled = false

    listEnvironmentRuns(token, envId)
      .then((data) => {
        if (cancelled) return
        setRuns(data.filter((run) => run.status === 'COMPLETED' || run.result_summary != null))
        setLoading(false)
      })
      .catch((err: unknown) => {
        console.error('Failed to load runs for comparison', err)
        if (cancelled) return
        setError(err instanceof Error ? err.message : 'Failed to load runs')
        setLoading(false)
      })

    return () => {
      cancelled = true
    }
  }, [envId, status, token])

  const requestedSelection = useMemo(() => {
    if (runs.length === 0) return []
    const availableIds = new Set(runs.map((run) => run.id))
    return searchParams
      .getAll('runId')
      .map(Number)
      .filter((runId) => availableIds.has(runId))
      .slice(0, MAX_COMPARE)
  }, [runs, searchParams])

  const selected = selectedOverride ?? requestedSelection
  // Selection order drives colours, so map ids rather than filtering `runs`.
  const selectedRuns = selected
    .map((runId) => runs.find((run) => run.id === runId))
    .filter((run): run is EnvironmentRun => run != null)

  const effectiveBaselineRunId =
    baselineRunId != null && selectedRuns.some((run) => run.id === baselineRunId)
      ? baselineRunId
      : (selectedRuns[0]?.id ?? null)
  const baselineColumnIndex =
    selectedRuns.length >= 2 && effectiveBaselineRunId != null
      ? Math.max(
          0,
          selectedRuns.findIndex((run) => run.id === effectiveBaselineRunId),
        )
      : undefined

  const toggleRun = (runId: number) => {
    setSelectedOverride((prev) => {
      const current = prev ?? selected
      if (current.includes(runId)) return current.filter((id) => id !== runId)
      if (current.length >= MAX_COMPARE) return current
      return [...current, runId]
    })
  }

  const batteryResetRuns = selectedRuns
    .filter((run) => {
      const result = firstResult(run)
      return result != null && batteryWasResetDaily(result)
    })
    .map((run) => `Run #${run.id}`)

  const runLegend: LegendItem[] = selectedRuns.map((run, index) => ({ label: `Run #${run.id}`, color: RUN_TOKENS[index] }))

  const kpiRows: ComparisonKpiRow[] = KPI_DEFS.map(({ isRatio, ...def }) => ({
    ...def,
    digits: isRatio ? 1 : 2,
    values: selectedRuns.map((run) => {
      const raw = firstResult(run)?.kpis?.[def.key]
      if (raw == null) return null
      return isRatio && Math.abs(raw) <= 1 ? raw * 100 : raw
    }),
  }))

  const barOption = (seriesKey: keyof RunSeries): EChartsOption => ({
    grid: { top: 12, right: 12, bottom: 24, left: 48 },
    legend: { show: false },
    tooltip: { trigger: 'axis' },
    xAxis: { type: 'category', data: MONTHS, axisTick: { show: false } },
    yAxis: { type: 'value', axisLabel: { formatter: '{value} kWh' } },
    series: selectedRuns.map((run, index) => {
      const hourly = firstResult(run)?.series?.[seriesKey]
      return {
        name: `Run #${run.id}`,
        type: 'bar',
        data: hourly ? hourlyToMonthly(hourly) : new Array(12).fill(0),
        itemStyle: { color: runColors[index], borderRadius: [3, 3, 0, 0] },
      }
    }),
  })

  return (
    <div className="look-grid min-h-full bg-(--surface-canvas) p-2.5">
      <div className="flex w-full flex-col gap-3">
        <div className="rounded-xl border border-(--border-default) bg-(--surface-bg) px-4 py-3.5 shadow-none">
          <PageHeader
            size="sm"
            title="Compare runs"
            description="Pick up to three completed runs to compare their KPIs and monthly energy side by side."
          />
        </div>

        <section className="overflow-hidden rounded-xl border border-(--border-default) bg-(--surface-bg) shadow-none">
          <div className="flex items-center justify-between gap-3 border-b border-(--border-subtle) px-4 py-3">
            <div className="flex min-w-0 items-baseline gap-2">
              <Text as="h2" size="sm" weight="semibold" className="text-(--text-default)">Completed runs</Text>
              <Text size="xs" tone="muted" className="hidden sm:inline">
                Select up to {MAX_COMPARE} runs; colours carry through the table and charts.
              </Text>
            </div>
            <span className="shrink-0 rounded-[5px] bg-(--surface-subtle) px-2 py-0.5 text-[11px] font-medium tabular-nums text-(--text-muted)">
              {selected.length}/{MAX_COMPARE} selected
            </span>
          </div>
          <div className="p-3.5">
            {loading ? (
              <div role="status" aria-label="Loading runs" className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
                {Array.from({ length: 3 }, (_, index) => (
                  <Skeleton key={index} className="h-18 w-full rounded-lg" />
                ))}
              </div>
            ) : error ? (
              <Alert variant="danger" title="Runs could not be loaded" description={error} />
            ) : runs.length === 0 ? (
              <EmptyState
                variant="dashed"
                size="compact"
                icon={<BarChart3 aria-hidden="true" />}
                title="No completed runs yet"
                description="Run an optimization experiment for this environment to compare its results."
                action={
                  <Button asChild size="sm">
                    <Link href={`/environments/${envId}/visualization`}>Run visualization</Link>
                  </Button>
                }
              />
            ) : (
              <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
                {runs.map((run) => {
                  const colorIndex = selected.indexOf(run.id)
                  const isSelected = colorIndex >= 0
                  const blocked = !isSelected && selected.length >= MAX_COMPARE
                  return (
                    <Card
                      key={run.id}
                      selectable
                      selectionMode="multiple"
                      selected={isSelected}
                      aria-disabled={blocked || undefined}
                      data-testid={`run-toggle-${run.id}`}
                      onClick={() => !blocked && toggleRun(run.id)}
                      className={cn('flex flex-col gap-1 rounded-lg p-3.5 shadow-none', blocked && 'cursor-not-allowed opacity-50')}
                    >
                      <div className="flex h-5 items-center">
                        {isSelected ? (
                          <Legend items={[{ label: `Run #${run.id}`, color: RUN_TOKENS[colorIndex] }]} />
                        ) : (
                          <Text variant="eyebrow" tone="muted">Run #{run.id}</Text>
                        )}
                      </div>
                      <Text size="xs" weight="semibold" truncate className="pr-6">{run.algorithm}</Text>
                      <Text mono size="xs" tone="muted">{formatDate(run.created_at)}</Text>
                    </Card>
                  )
                })}
              </div>
            )}
          </div>
        </section>

        {selectedRuns.length > 0 ? (
          <>
            <section
              className="overflow-hidden rounded-xl border border-(--border-default) bg-(--surface-bg) shadow-none"
              aria-labelledby="kpi-comparison-heading"
            >
              <div className="flex flex-wrap items-baseline justify-between gap-2 border-b border-(--border-subtle) px-4 py-3">
                <Text as="h2" id="kpi-comparison-heading" size="sm" weight="semibold" className="text-(--text-default)">
                  KPI comparison
                </Text>
                {baselineColumnIndex !== undefined && selectedRuns[baselineColumnIndex] && (
                  <Text size="xs" tone="muted">
                    Baseline: Run #{selectedRuns[baselineColumnIndex].id}
                  </Text>
                )}
              </div>
              <div className="flex flex-col gap-3 p-3.5">
                {batteryResetRuns.length > 0 && (
                  <Alert
                    variant="warning"
                    title={`Battery reset every day: ${batteryResetRuns.join(', ')}`}
                    description={BATTERY_RESET_EXPLANATION}
                  />
                )}
                <ComparisonKpiTable
                  data-testid="kpi-table"
                  columns={selectedRuns.map((run, index) => ({ id: run.id, label: `Run #${run.id}`, color: RUN_TOKENS[index] }))}
                  rows={kpiRows}
                  baselineColumnIndex={baselineColumnIndex}
                  onSelectBaseline={(idx) => setBaselineRunId(selectedRuns[idx]?.id ?? null)}
                />
              </div>
            </section>

            <div className="grid gap-3 lg:grid-cols-3">
              {SERIES_CHARTS.map((chart) => (
                <ChartCard key={chart.key} title={chart.title} description={chart.description} legend={runLegend} height={220}>
                  <EChartsBase option={barOption(chart.key)} height="100%" />
                </ChartCard>
              ))}
            </div>
          </>
        ) : (
          !loading && !error && runs.length > 0 && (
            <div className="rounded-xl border border-(--border-default) bg-(--surface-bg) p-3.5 shadow-none">
              <EmptyState
                variant="dashed"
                size="compact"
                icon={<BarChart3 aria-hidden="true" />}
                title="Select a run to start comparing"
                description="KPIs and monthly charts appear here once at least one run is selected."
              />
            </div>
          )
        )}
      </div>
    </div>
  )
}
