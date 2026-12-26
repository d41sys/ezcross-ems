'use client'

/**
 * Optimization — Screen C: Results.
 *
 * Built on DS primitives (PageHeader, Card, Tabs, Badge, Text) with the experiments charts:
 * - PageHeader: compact back row, title, status badge + duration + EXP id + engine · env, Edit & Rerun.
 * - PageHeader stats: up to 4 KPIs in one divided card (only metrics present on the run).
 * - Tabs (with icons): Overview | Explainability (with count badge); panels slide in.
 * - Overview:
 *   1. Optimisation KPI comparison across algorithms (OptimizationResultsChart)
 *   2. Aggregator substation dispatch (AggregatorSubstationChart)
 *   3. Building dispatch (BuildingDispatchChart with building selector dropdown)
 *   4. Energy flow Sankey + demand intensity heatmap (from the run's own data)
 *   5. 24 h dispatch schedule (OptimizationDispatchChart)
 *   6. Run details (Run / Configuration / Solver) and the execution log (Events / Output), as on forecast results.
 * - Explainability tab: ExplanationLab.
 */

import dynamic from 'next/dynamic'
import { useEffect, useMemo, useState } from 'react'
import { useParams, useRouter } from 'next/navigation'
import {
  BarChart3,
  DollarSign,
  Euro,
  LayoutDashboard,
  Leaf,
  Settings2,
  RefreshCw,
  Sparkles,
  Sun,
  Zap,
} from '@/components/ui/solar-icons'

import {
  Alert,
  Button,
  Skeleton,
  Badge,
  Link,
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
  Text,
  toast,
  PageHeader,
  type CardStatTone,
} from '@/components/ui'
import type { Experiment } from '@/lib/api/experiments'
import type {
  AggregatorDispatchPoint,
  BuildingDispatchPoint,
  OptimizationDispatchPoint,
} from '@/components/experiments/results-chart'
import { EnergyTimeSeriesLink } from '@/components/charts/energy-time-series-link'
import { ExplanationLab } from '@/components/explanation-lab/explanation-lab'
import { ExecutionLog } from '@/components/forecasting/results/execution-log'
import { DetailColumn, DetailField, RunDetailsCard } from '@/components/forecasting/results/run-details'
import { formatMinutes, formatRawOutput } from '@/components/forecasting/results/run-data'
import { listExplanations, triggerExplanation } from '@/lib/api/experiment-explanations'
import type { ExplanationArtifact } from '@/types/explanation-artifact'
import { useDemoExperiment, type ExperimentResults } from '../shared/useDemoData'
import { DemandIntensityCard, EnergyFlowCard } from '../shared/result-charts'
import { ResultsLoadingShell } from '@/components/layout'
import { useExperimentsV2 } from '../store'
import { formatCurrency, formatDateTime, formatDuration, formatNumber } from '@/lib/formatters'

const chartFallback = () => <Skeleton className="h-[300px] w-full rounded-token-lg" aria-label="Loading chart" />

const OptimizationResultsChart = dynamic(
  () => import('@/components/experiments/results-chart').then(m => ({ default: m.OptimizationResultsChart })),
  { ssr: false, loading: chartFallback },
)
const OptimizationDispatchChart = dynamic(
  () => import('@/components/experiments/results-chart').then(m => ({ default: m.OptimizationDispatchChart })),
  { ssr: false, loading: chartFallback },
)
const AggregatorSubstationChart = dynamic(
  () => import('@/components/experiments/results-chart').then(m => ({ default: m.AggregatorSubstationChart })),
  { ssr: false, loading: chartFallback },
)
const BuildingDispatchChart = dynamic(
  () => import('@/components/experiments/results-chart').then(m => ({ default: m.BuildingDispatchChart })),
  { ssr: false, loading: chartFallback },
)

/* ── KPI configuration matching experiments results page ────────────────── */

interface KpiMeta {
  label: string
  sub: string
  unit?: string
  icon: typeof DollarSign
  tone: CardStatTone
  toStr: (v: number) => string
}

const KPI_META: Record<string, KpiMeta> = {
  aggregator_margin_eur: {
    label: 'Aggregator margin',
    sub: 'Operating profit',
    icon: DollarSign,
    tone: 'success',
    toStr: formatCurrency,
  },
  grid_import_kwh: {
    label: 'Grid import',
    sub: 'Energy from grid',
    unit: 'kWh',
    icon: BarChart3,
    tone: 'blue',
    toStr: (v) => formatNumber(Math.round(v)),
  },
  pv_generation_kwh: {
    label: 'PV generation',
    sub: 'Total solar produced',
    unit: 'kWh',
    icon: Sun,
    tone: 'yellow',
    toStr: (v) => formatNumber(Math.round(v)),
  },
  self_sufficiency_pct: {
    label: 'Self-sufficiency',
    sub: 'Local generation share',
    unit: '%',
    icon: Leaf,
    tone: 'success',
    toStr: (v) => formatNumber(v, 1),
  },
  self_consumption_pct: {
    label: 'Self-consumption',
    sub: 'Generation consumed on-site',
    unit: '%',
    icon: Sun,
    tone: 'yellow',
    toStr: (v) => formatNumber(v, 1),
  },
  peak_reduction_pct: {
    label: 'Peak reduction',
    sub: 'vs baseline demand',
    unit: '%',
    icon: Zap,
    tone: 'warning',
    toStr: (v) => formatNumber(v, 1),
  },
  cost_saving: {
    label: 'Cost saving',
    sub: 'vs no-battery baseline, run horizon',
    icon: Euro,
    tone: 'success',
    toStr: formatCurrency,
  },
}

const KPI_KEYS = [
  'aggregator_margin_eur',
  'self_sufficiency_pct',
  'peak_reduction_pct',
  'cost_saving',
]

const num = (v: unknown): number | null =>
  typeof v === 'number' && Number.isFinite(v) ? v : null

type GenericRow = Record<string, number | string>

function isAggregatorPoint(p: GenericRow): p is GenericRow & AggregatorDispatchPoint {
  return (
    typeof p.substationImport === 'number' ||
    typeof p.substationExport === 'number' ||
    typeof p.netLoad === 'number' ||
    typeof p.wholesalePrice === 'number' ||
    typeof p.retailTariffImp === 'number' ||
    typeof p.retailTariffExp === 'number'
  )
}

function isDispatchPoint(p: GenericRow): p is GenericRow & OptimizationDispatchPoint {
  return typeof p.t === 'string' && (
    typeof p.demand === 'number' ||
    typeof p.gridImport === 'number' ||
    typeof p.pv === 'number'
  )
}

/* ── Screen ─────────────────────────────────────────────────────────────── */

export function ResultsPage({ token }: { token: string }) {
  const router = useRouter()
  const params = useParams<{ runId: string }>()
  const id = Number.parseInt(params.runId.replace(/^EXP-/, ''), 10)
  const expIdNum = Number.isNaN(id) ? null : id
  const resTab = useExperimentsV2((s) => s.resTab)
  const setResTab = useExperimentsV2((s) => s.setResTab)
  const justRan = useExperimentsV2((s) => s.justRan)
  const markRan = useExperimentsV2((s) => s.markRan)

  const { experiment, results, loading, error, resultsError, retry } = useDemoExperiment(expIdNum, token)

  const [explanations, setExplanations] = useState<ExplanationArtifact[]>([])
  const [isGeneratingExplanation, setIsGeneratingExplanation] = useState(false)
  const [explanationError, setExplanationError] = useState<string | null>(null)
  const [explanationsFailed, setExplanationsFailed] = useState(false)

  useEffect(() => {
    if (!expIdNum || !token) return
    let mounted = true
    void listExplanations(expIdNum, token).then(arts => {
      if (!mounted) return
      setExplanations(arts)
      setExplanationsFailed(false)
    }).catch(() => {
      if (mounted) setExplanationsFailed(true)
    })
    return () => { mounted = false }
  }, [expIdNum, token])

  const generateExplanations = async () => {
    if (!expIdNum || !token) return
    setIsGeneratingExplanation(true)
    setExplanationError(null)
    try {
      await triggerExplanation(expIdNum, token)
      setExplanations(await listExplanations(expIdNum, token))
      setExplanationsFailed(false)
    } catch {
      setExplanationError('Explanation generation failed. Please try again.')
    } finally {
      setIsGeneratingExplanation(false)
    }
  }

  useEffect(() => {
    if (justRan && experiment?.status === 'completed') {
      markRan(false)
      toast.success(`Run complete — EXP-${experiment.id} · ${formatDuration(experiment.durationSec)}`, {
        id: `run-complete-${experiment.id}`,
      })
    }
  }, [justRan, markRan, experiment])

  if (loading) {
    return <ResultsLoadingShell label="Loading optimization run" back={{ href: '/optimization', label: 'Optimization' }} kpis={4} />
  }

  if (error || !experiment) {
    return (
      <div className="look-grid min-h-full bg-(--surface-canvas) p-2.5">
        <div className="flex w-full flex-col gap-3">
          <Alert
            variant="danger"
            title="Could not load this optimization run"
            description={error ?? 'Not found.'}
            action={
              <Button asChild variant="outline">
                <Link href="/optimization" animation="none">Back to optimization</Link>
              </Button>
            }
          />
        </div>
      </div>
    )
  }

  const stats = kpiStats(results)

  return (
    <div className="look-grid min-h-full bg-(--surface-canvas) p-2.5">
      <div className="flex w-full flex-col gap-3">
        <Tabs value={resTab} onValueChange={(value) => setResTab(value as 'overview' | 'xai')} className="flex flex-col gap-3">
          <section className="rounded-xl border border-(--border-default) bg-(--surface-bg) px-4 py-3.5 shadow-none">
            <PageHeader
              size="sm"
              title={experiment.name}
              back={{ href: '/optimization', label: 'Optimization' }}
              badge={<Badge status={experiment.status} />}
              description={[
                `EXP-${experiment.id}`,
                experiment.engineName,
                experiment.environmentName || 'workspace run',
                formatDuration(experiment.durationSec),
              ]
                .filter(Boolean)
                .join(' · ')}
              actions={
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  onClick={() => router.push(`/optimization/new?clone=${experiment.id}`)}
                >
                  <Settings2 aria-hidden="true" />
                  Edit and rerun
                </Button>
              }
              stats={stats.length > 0 ? stats : undefined}
            />
            <div className="mt-3 border-t border-(--border-subtle) pt-2.5">
              <TabsList>
                <TabsTrigger value="overview" icon={LayoutDashboard}>
                  Overview
                </TabsTrigger>
                <TabsTrigger value="xai" icon={Sparkles}>
                  Explainability
                  {explanations.length > 0 ? <Badge size="sm" mono>{explanations.length}</Badge> : null}
                </TabsTrigger>
              </TabsList>
            </div>
          </section>

          <TabsContent value="overview" className="mt-0 flex flex-col gap-3">
            <OverviewTab experiment={experiment} results={results} resultsError={resultsError} onRetry={retry} />
            <OptimizationRunDetails experiment={experiment} results={results} />
          </TabsContent>

          <TabsContent value="xai" className="mt-0" aria-label="Explanation lab">
            <ExplanationLab
              artifacts={explanations}
              experimentId={experiment.id}
              onGenerate={generateExplanations}
              generating={isGeneratingExplanation}
              generationError={explanationError}
              loadFailed={explanationsFailed}
            />
          </TabsContent>
        </Tabs>
      </div>
    </div>
  )
}

function kpiStats(results: ExperimentResults | null) {
  const metrics = results?.metrics ?? {}
  return KPI_KEYS.flatMap((key) => {
    const meta = KPI_META[key]
    const val = num(metrics[key])
    if (meta == null || val == null) return []
    return [{ label: meta.label, sublabel: meta.sub, value: meta.toStr(val), unit: meta.unit, icon: <meta.icon />, tone: meta.tone }]
  })
}

function OverviewTab({
  experiment,
  results,
  resultsError,
  onRetry,
}: {
  experiment: Experiment
  results: ExperimentResults | null
  resultsError: string | null
  onRetry: () => void
}) {
  const aggRows = useMemo(
    () =>
      ((results?.aggregatorChartData ?? results?.chartData ?? []) as unknown as GenericRow[]).filter(isAggregatorPoint),
    [results],
  )
  const buildings = results?.buildingChartData ?? {}
  const buildingNames = results?.buildingNames ?? Object.keys(buildings)

  const dispatchData = useMemo(
    () => (results?.chartData ?? []).filter(isDispatchPoint),
    [results],
  )
  const perAlgorithm = results?.perAlgorithm
  const hasPerAlgorithm = perAlgorithm && Object.keys(perAlgorithm).length > 0

  if (!results) {
    if (resultsError) {
      return (
        <Alert
          variant="danger"
          title="Could not load the results"
          description={`${resultsError} The run itself is complete.`}
          action={
            <Button type="button" variant="outline" size="sm" onClick={onRetry}>
              <RefreshCw aria-hidden="true" />
              Retry
            </Button>
          }
        />
      )
    }
    return experiment.status === 'failed' ? (
      <Alert
        variant="danger"
        title="The run failed"
        description={experiment.errorMessage ?? 'The worker reported no reason. Check the execution log below.'}
      />
    ) : (
      <Alert
        variant="info"
        title={experiment.status === 'completed' ? 'No results stored for this run' : 'Optimising…'}
        description={
          experiment.status === 'completed'
            ? 'The run finished without writing results.'
            : 'Charts appear here as soon as the solver finishes. Follow progress in the execution log below.'
        }
      />
    )
  }

  return (
    <div className="flex flex-col gap-3">
      {hasPerAlgorithm && <OptimizationResultsChart perAlgorithm={perAlgorithm} kpiIds={experiment.kpiIds} />}

      <EnergyTimeSeriesLink key={experiment.id}>
        {aggRows.length > 0 && <AggregatorSubstationChart data={aggRows} />}

        {buildingNames.length > 0 && (
          <BuildingDispatchChart
            buildingData={buildings as unknown as Record<string, BuildingDispatchPoint[]>}
            buildingNames={buildingNames}
          />
        )}

        <div className="grid grid-cols-1 gap-3 xl:grid-cols-2">
          <EnergyFlowCard results={results} />
          <DemandIntensityCard results={results} />
        </div>

        {dispatchData.length > 0 && <OptimizationDispatchChart data={dispatchData} />}
      </EnergyTimeSeriesLink>
    </div>
  )
}

/* ── Run details + execution log (same bottom as forecast results) ────────── */

const SCOPE_LABELS: Record<string, string> = { building: 'Single building', lec: 'Energy community', all: 'All buildings' }

function OptimizationRunDetails({ experiment, results }: { experiment: Experiment; results: ExperimentResults | null }) {
  const settings = results?.solverSettings ?? {}
  const solver = results?.solverStatus
  const buildings = experiment.metalearnConfig?.buildings ?? results?.buildingNames ?? []
  const stepSeconds = experiment.metalearnConfig?.secondsPerTimeStep
  const rawOutput = useMemo(() => formatRawOutput(results?.rawOutput), [results?.rawOutput])
  const running = experiment.status === 'running' || experiment.status === 'queued'
  // Only settings the run reported: nothing is filled in from engine defaults.
  const setting = (key: string, unit = '') => (settings[key] == null ? null : `${String(settings[key])}${unit}`)
  const settingFields = [
    { label: 'Scheduling', value: setting('scheduling_mode') },
    { label: 'Grid limit', value: setting('grid_nominal_power', ' kW') },
    { label: 'Retail import', value: setting('prosumer_retail_import_price', ' €/kWh') },
    { label: 'Retail export', value: setting('prosumer_retail_export_price', ' €/kWh') },
  ].filter((f): f is { label: string; value: string } => f.value != null)

  return (
    <div className="flex flex-col gap-3">
      <RunDetailsCard>
        <DetailColumn title="Run">
          <DetailField label="Service" value={experiment.service} />
          <DetailField label="Engine" value={experiment.engineName || experiment.engineId} />
          <DetailField label="Duration" value={formatDuration(experiment.durationSec)} />
          <DetailField label="Status" value={experiment.status} />
          <DetailField label="Created" value={formatDateTime(experiment.createdAt)} size="xs" />
          <DetailField
            label="Completed"
            value={experiment.completedAt ? formatDateTime(experiment.completedAt) : experiment.status === 'completed' ? '—' : 'Pending'}
            size="xs"
          />
        </DetailColumn>

        <DetailColumn title="Configuration">
          <DetailField label="Environment" value={experiment.environmentName || '—'} />
          <DetailField label="Scope" value={experiment.optimizationScope ? SCOPE_LABELS[experiment.optimizationScope] : '—'} />
          <DetailField label="Horizon" value={`${experiment.forecastHorizonDays} day${experiment.forecastHorizonDays === 1 ? '' : 's'}`} />
          <DetailField label="Resolution" value={stepSeconds ? formatMinutes(stepSeconds / 60) : '—'} />
          {settingFields.map((f) => (
            <DetailField key={f.label} label={f.label} value={f.value} />
          ))}
          {buildings.length > 0 && (
            <div className="col-span-2">
              <DetailField label={`Buildings (${buildings.length})`} value={buildings.join(', ')} size="xs" />
            </div>
          )}
        </DetailColumn>

        <DetailColumn title="Solver">
          <div className="col-span-2">
            <DetailField label="Algorithms" value={experiment.algorithmIds.length > 0 ? experiment.algorithmIds.join(' → ') : '—'} />
          </div>
          <DetailField label="Solver status" value={solver?.status_name ?? '—'} />
          <DetailField label="Objective" value={solver?.objective != null ? formatCurrency(solver.objective) : '—'} />
          <DetailField label="MIP gap" value={solver?.mip_gap != null ? String(solver.mip_gap) : setting('mip_gap') ?? '—'} />
          <DetailField label="Time limit" value={setting('time_limit', ' s') ?? '—'} />
          {experiment.kpiIds.length > 0 && (
            <div className="col-span-2 flex flex-col gap-1.5">
              <Text size="xs" tone="muted">KPIs computed</Text>
              <div className="flex flex-wrap gap-1.5">
                {experiment.kpiIds.map((kpi) => (
                  <Badge key={kpi} variant="outline" size="sm" mono>{kpi}</Badge>
                ))}
              </div>
            </div>
          )}
        </DetailColumn>
      </RunDetailsCard>

      <ExecutionLog
        logs={experiment.logs}
        live={running}
        rawOutput={rawOutput}
        bodyClassName="max-h-80"
      />
    </div>
  )
}
