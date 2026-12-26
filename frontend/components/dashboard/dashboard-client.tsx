'use client'

import dynamic from 'next/dynamic'
import { useCallback, useEffect, useMemo, useState, type ReactNode } from 'react'
import { useRouter } from 'next/navigation'
import { useSession } from 'next-auth/react'
import { AnimatePresence, motion, useReducedMotion } from 'framer-motion'

import { DashboardSkeleton, HOME_LAYOUT } from '@/components/dashboard/dashboard-skeleton'
import { DispatchCalendar } from '@/components/dashboard/dispatch-calendar'
import { HomeComposer } from '@/components/dashboard/home-composer'
import { WorkspaceInventory } from '@/components/dashboard/workspace-inventory'
import { clockOf, splitDispatchDays } from '@/components/dashboard/dispatch-days'
import { dispatchPowerSeries, type BuildingDispatchPoint } from '@/components/experiments/results-chart'
import { formatMinutes } from '@/components/forecasting/results/run-data'
import {
  Alert,
  Badge,
  BuildingEnvIcon,
  Button,
  CardStat,
  CommunityEnvIcon,
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
  EmptyState,
  InventoryWorkbenchIcon,
  LayersScopeIcon,
  Link,
  MicrogridEnvIcon,
  MoreDotsIcon,
  PlusWorkbenchIcon,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  Skeleton,
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
  Text,
  type WorkbenchIcon,
} from '@/components/ui'
import {
  getEnvironments,
  getExperimentResults,
  getExperiments,
  type Environment,
  type Experiment,
  type ExperimentResults,
} from '@/lib/api'
import { formatDate, formatDuration, formatNumber } from '@/lib/formatters'

const chartFallback = () => <Skeleton className="min-h-48 flex-1 rounded-md" aria-label="Loading chart" />
const EnergyTimeSeriesChart = dynamic(
  () => import('@/components/charts/energy-time-series-chart').then((m) => ({ default: m.EnergyTimeSeriesChart })),
  { ssr: false, loading: chartFallback },
)

/** Environments the list shows before "Show more". */
const LIST_ROWS = 5

/** An environment with its optimisation runs, newest first. */
interface Site {
  environment: Environment
  runs: Experiment[]
}

/** A "completed" row with no recorded start or finish was seeded, not solved. */
const isSample = (e: Experiment) => e.status === 'completed' && e.completedAt == null && e.durationSec == null
const finishedAt = (e: Experiment) => (e.completedAt ? Date.parse(e.completedAt) : 0)
const lastActivity = (site: Site) => {
  const newest = site.runs[0]
  return newest ? Date.parse(newest.completedAt ?? newest.createdAt) : 0
}

function useSites(token: string | undefined): { sites: Site[] | null; failed: boolean; reload: () => void } {
  const [sites, setSites] = useState<Site[] | null>(null)
  const [failed, setFailed] = useState(false)
  const [attempt, setAttempt] = useState(0)
  useEffect(() => {
    if (!token) return
    let alive = true
    void Promise.all([getExperiments(token), getEnvironments(token)])
      .then(([all, environments]) => {
        // Runs with a recorded finish first, newest first; the rest by creation date.
        const runs = all
          .filter((e) => e.service === 'optimisation')
          .sort((a, b) => finishedAt(b) - finishedAt(a) || Date.parse(b.createdAt) - Date.parse(a.createdAt))
        const loaded = environments.map((environment) => ({ environment, runs: runs.filter((run) => run.environmentId === environment.id) }))
        // "Recent" is the newest run of each environment; environments with no run keep the server's order after them.
        loaded.sort((a, b) => lastActivity(b) - lastActivity(a))
        if (alive) setSites(loaded)
      })
      .catch(() => alive && setFailed(true))
    return () => {
      alive = false
    }
    // The token, not the session object: the object is replaced on every session refresh.
  }, [token, attempt])
  const reload = useCallback(() => {
    setFailed(false)
    setAttempt((n) => n + 1)
  }, [])
  return { sites, failed, reload }
}

interface CachedResultEntry {
  results: ExperimentResults | null
  error: string | null
}

/** The result of the run on show, read when it is first shown. Distinguishes fetch failure from an empty run. */
function useResults(
  id: number | undefined,
  token: string | undefined,
): { results: ExperimentResults | null | undefined; error: string | null; retry: () => void } {
  const [cache, setCache] = useState<Record<number, CachedResultEntry>>({})
  const entry = id !== undefined ? cache[id] : undefined
  const known = entry !== undefined

  useEffect(() => {
    if (id === undefined || !token || known) return
    let alive = true
    void getExperimentResults(id, token)
      .then((results) => {
        if (!alive) return
        setCache((current) => ({ ...current, [id]: { results, error: null } }))
      })
      .catch((err: unknown) => {
        if (!alive) return
        const message =
          err instanceof Error && err.message ? err.message : 'The run result could not be loaded from the server.'
        setCache((current) => ({ ...current, [id]: { results: null, error: message } }))
      })
    return () => {
      alive = false
    }
  }, [id, token, known])

  const retry = useCallback(() => {
    if (id === undefined) return
    setCache((current) => {
      if (!(id in current)) return current
      const next = { ...current }
      delete next[id]
      return next
    })
  }, [id])

  if (id === undefined) {
    return { results: null, error: null, retry }
  }
  return {
    results: entry ? entry.results : undefined,
    error: entry?.error ?? null,
    retry,
  }
}

// ── What a run shows ──────────────────────────────────────────────────────────

const TYPE_LABELS: Record<Environment['environment_type'], string> = {
  BUILDING: 'Single building',
  LEC: 'Energy community',
  GRID_NETWORK: 'Grid network',
}
// Beside its icon a scope needs one word; the environment rows keep the long TYPE_LABELS.
const SCOPE_LABELS: Record<string, string> = { building: 'Building', lec: 'Community', all: 'All buildings' }
const TYPE_SCOPES: Record<Environment['environment_type'], string> = { BUILDING: 'Building', LEC: 'Community', GRID_NETWORK: 'Grid network' }
const SCOPE_ICONS: Record<string, WorkbenchIcon> = {
  Building: BuildingEnvIcon,
  Community: CommunityEnvIcon,
  'All buildings': LayersScopeIcon,
  'Grid network': MicrogridEnvIcon,
}

type Field = { label: string; value: ReactNode }

/** A scope or type with its icon; the word stays, so the icon is decoration. */
function Scope({ label }: { label: string }) {
  const Icon = SCOPE_ICONS[label]
  return (
    // Baseline-aligned so the word sits on its label's line; the icon centres on the word.
    <span className="inline-flex items-baseline gap-1.5">
      {Icon ? <Icon size={14} aria-hidden="true" className="shrink-0 self-center text-(--text-muted)" /> : null}
      {label}
    </span>
  )
}

/** A figure in ink with its unit muted after a space ("15 min", "4 s"); anything else as it is. */
function Measure({ text }: { text: string }) {
  const match = /^([\d.,]+)\s?([a-z]+)$/i.exec(text)
  if (!match) return <>{text}</>
  return (
    <>
      {match[1]} <span className="text-(--text-muted)">{match[2]}</span>
    </>
  )
}

/** "metalearn_gurobi_aggregator" under the engine "metalearn" reads "Gurobi aggregator"; the full id stays in the tooltip. */
export function shortAlgorithm(id: string, engineId: string): string {
  const rest = (id.startsWith(`${engineId}_`) ? id.slice(engineId.length + 1) : id).replaceAll('_', ' ')
  return rest.charAt(0).toUpperCase() + rest.slice(1)
}

/** The brief configuration of a run, in a fixed order; a field the run did not record is left out. */
function runFields(e: Experiment): Field[] {
  const step = e.metalearnConfig?.secondsPerTimeStep
  const engine = e.engineName || e.engineId
  const scope = e.optimizationScope ? SCOPE_LABELS[e.optimizationScope] : undefined
  // Engine and algorithm are tags in the violet tone: 4.74:1 at 11px on the rail grey (info measured 3.34:1, blue 4.24:1).
  return [
    { label: 'Engine', value: engine && <Badge variant="market_price" size="sm">{engine}</Badge> },
    {
      label: 'Algorithm',
      value: e.algorithmIds.length > 0 && (
        <Badge variant="market_price" size="sm" title={e.algorithmIds.join(', ')}>
          {e.algorithmIds.map((id) => shortAlgorithm(id, e.engineId)).join(', ')}
        </Badge>
      ),
    },
    { label: 'Scope', value: scope && <Scope label={scope} /> },
    { label: 'Horizon', value: <Measure text={`${e.forecastHorizonDays} day${e.forecastHorizonDays === 1 ? '' : 's'}`} /> },
    { label: 'Time step', value: step && <Measure text={formatMinutes(step / 60)} /> },
    ...(e.completedAt
      ? [
          { label: 'Finished', value: formatDate(e.completedAt) },
          { label: 'Solve time', value: e.durationSec != null && <Measure text={formatDuration(e.durationSec)} /> },
        ]
      : [
          { label: 'Created', value: formatDate(e.createdAt) },
          ...(isSample(e) ? [{ label: 'Status', value: 'Not run' }] : []),
        ]),
  ].filter((field) => field.value)
}

/** An environment with no run yet still says what it is. */
function environmentFields({ environment }: Site): Field[] {
  return [
    { label: 'Type', value: <Scope label={TYPE_SCOPES[environment.environment_type]} /> },
    { label: 'Country', value: environment.country },
    { label: 'Status', value: environment.status === 'PUBLISHED' ? 'Published' : 'Draft' },
  ].filter((field) => field.value)
}

// The result page's four figures (`ResultsPage.tsx`, KPI_META), in sentence case and with money in one format.
// Units are muted at the figure's own size, as in the configuration: "€13.69", "1.4 %".
const MUTED_UNIT = 'font-normal text-(--text-muted)'
const percent = (v: number) => (
  <>
    {formatNumber(v, 1)} <span className={MUTED_UNIT}>%</span>
  </>
)
const EURO = new Intl.NumberFormat('en-GB', { style: 'currency', currency: 'EUR', minimumFractionDigits: 2, maximumFractionDigits: 2 })
const money = (v: number) => (
  <>
    {EURO.formatToParts(v).map((part, i) =>
      part.type === 'currency' ? (
        <span key={i} className={MUTED_UNIT}>
          {part.value}
        </span>
      ) : (
        part.value
      ),
    )}
  </>
)
const KPIS: { key: string; label: string; sub: string; format: (v: number) => ReactNode }[] = [
  { key: 'aggregator_margin_eur', label: 'Aggregator margin', sub: 'Operating profit', format: money },
  { key: 'self_sufficiency_pct', label: 'Self-sufficiency', sub: 'Local generation share', format: percent },
  { key: 'peak_reduction_pct', label: 'Peak reduction', sub: 'vs baseline demand', format: percent },
  { key: 'cost_saving', label: 'Cost saving', sub: 'vs no-battery baseline', format: money },
]

/** One badge a run: a seeded run says so, any other shows its state. */
function RunBadge({ experiment }: { experiment: Experiment }) {
  return isSample(experiment) ? (
    <Badge variant="warning" size="sm">
      Sample data
    </Badge>
  ) : (
    <Badge status={experiment.status} size="sm" />
  )
}

const buildingsOf = (results: ExperimentResults | null | undefined) =>
  results ? (results.buildingNames ?? Object.keys(results.buildingChartData ?? {})) : []

// ── Rail: which environment, and how its run was set up ───────────────────────

const RAIL_LABEL = 'flex h-7 shrink-0 items-center justify-between px-2'
// Flat hairline side panels on the dotted canvas — zero drop shadows.
const BLOCK = 'rounded-xl border border-(--border-default) bg-(--surface-bg) p-2.5 shadow-none'
const shortDate = (time: number) => new Date(time).toLocaleDateString('en-GB', { day: 'numeric', month: 'short' })
const runCount = (site: Site) => (site.runs.length === 0 ? 'no runs yet' : `${site.runs.length} run${site.runs.length === 1 ? '' : 's'}`)

function EnvironmentList({ sites }: { sites: Site[] }) {
  const [all, setAll] = useState(false)
  const shown = all ? sites : sites.slice(0, LIST_ROWS)
  return (
    <section
      aria-labelledby="environments-heading"
      className={`flex max-h-[40%] min-h-0 shrink-0 flex-col ${BLOCK}`}
    >
      <div className={RAIL_LABEL}>
        <Text as="h2" id="environments-heading" variant="caption" weight="medium">
          Recent environments
        </Text>
        <span className="rounded-md bg-(--surface-subtle) px-1.5 py-0.5 text-[11px] font-medium tabular-nums text-(--text-muted)">
          {sites.length}
        </span>
      </div>
      {/* A fixed share of the rail at most; more rows scroll in here. */}
      <div className="flex min-h-0 flex-1 flex-col overflow-y-auto">
        <TabsList aria-label="Recent environments" className="gap-px">
          {shown.map((site) => (
            <TabsTrigger
              key={site.environment.id}
              value={String(site.environment.id)}
              // Read out as one phrase; the visible parts alone would run together.
              aria-label={`${site.environment.name}, ${TYPE_LABELS[site.environment.environment_type]}, ${runCount(site)}${site.runs.length > 0 ? `, last run ${shortDate(lastActivity(site))}` : ''}`}
              className="h-auto flex-col items-stretch gap-px whitespace-normal border-0 px-2 py-[5px] shadow-none"
            >
              <span className="flex items-baseline justify-between gap-3">
                <span
                  className="truncate text-(--text-default) group-data-[state=active]/tab:text-(--accent-text)"
                  title={site.environment.name}
                >
                  {site.environment.name}
                </span>
                {site.runs.length > 0 ? (
                  <Text variant="caption" className="shrink-0 font-normal tabular-nums">
                    {shortDate(lastActivity(site))}
                  </Text>
                ) : null}
              </span>
              <Text variant="caption" truncate className="font-normal">
                {TYPE_LABELS[site.environment.environment_type]}, {runCount(site)}
              </Text>
            </TabsTrigger>
          ))}
        </TabsList>
        {shown.length < sites.length ? (
          <Button variant="ghost" size="sm" className="mt-0.5 h-7 self-start px-2 font-normal text-(--text-soft)" onClick={() => setAll(true)}>
            Show more
          </Button>
        ) : null}
      </div>
    </section>
  )
}

// Inspector rows: label at the left, value at the right edge, both in ink.
const FIELDS = 'grid grid-cols-[max-content_minmax(0,1fr)] gap-x-4'
// No edge and no fill: the value with its chevron, and a hover wash that darkens (lightens on ink) whatever block it is on.
// Pulled 8px right so its chevron ends on the same edge as the plain values below.
const PICKER = 'h-7 w-fit max-w-full justify-self-end -mr-2 gap-1.5 border-0 bg-transparent px-2 shadow-none hover:bg-(--surface-hover)'

/** What went into the result on show. Picking another run or building redraws the chart and the figures. */
function Configuration({
  site,
  run,
  buildings,
  building,
  onRun,
  onBuilding,
}: {
  site: Site
  run: Experiment | undefined
  buildings: string[]
  building: string
  onRun: (id: string) => void
  onBuilding: (name: string) => void
}) {
  const fields = run ? runFields(run) : environmentFields(site)
  return (
    <section
      aria-labelledby="configuration-heading"
      className={`flex min-h-0 flex-1 flex-col overflow-y-auto ${BLOCK}`}
    >
      <Text as="h2" id="configuration-heading" variant="caption" weight="medium" className={RAIL_LABEL}>
        Configuration
      </Text>
      {run ? (
        <div className={`${FIELDS} items-center gap-y-1 px-2`}>
          <Text size="sm" tone="muted" id="home-run-label">
            Run
          </Text>
          <Select value={String(run.id)} onValueChange={onRun}>
            <SelectTrigger id="home-run" aria-labelledby="home-run-label" className={PICKER}>
              {/* The run's name is the heading beside this; here its number is enough. */}
              <SelectValue>EXP-{run.id}</SelectValue>
            </SelectTrigger>
            <SelectContent>
              {site.runs.map((experiment) => (
                <SelectItem key={experiment.id} value={String(experiment.id)}>
                  EXP-{experiment.id} {experiment.name}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          {buildings.length > 0 ? (
            <>
              <Text size="sm" tone="muted" id="home-building-label">
                Building
              </Text>
              <Select value={building} onValueChange={onBuilding}>
                <SelectTrigger id="home-building" aria-labelledby="home-building-label" className={PICKER}>
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {buildings.map((name) => (
                    <SelectItem key={name} value={name}>
                      {name}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </>
          ) : null}
        </div>
      ) : null}
      {/* Subtle hairline divider parts the pickers from the recorded run settings (reference inspector rhythm). */}
      {run ? (
        <Text as="h3" variant="caption" weight="medium" className={`${RAIL_LABEL} mt-2.5 border-t border-(--border-subtle) pt-2`}>
          Run settings
        </Text>
      ) : null}
      {/* Muted property keys on the left, crisp medium values on the right (matches the reference inspector). */}
      <dl className={`${FIELDS} items-baseline gap-y-1 px-2`}>
        {fields.flatMap((field) => [
          <Text as="dt" size="sm" tone="muted" key={field.label}>
            {field.label}
          </Text>,
          <Text as="dd" size="sm" weight="medium" className="flex min-h-7 items-center justify-end py-1 text-right tabular-nums" key={`${field.label}-value`}>
            <span className="break-words">{field.value}</span>
          </Text>,
        ])}
      </dl>
    </section>
  )
}

// ── Main: the result. Its chart, then its figures ─────────────────────────────

function localDateFromIso(iso: string | null | undefined): Date {
  const ms = iso ? Date.parse(iso) : NaN
  const base = Number.isFinite(ms) ? new Date(ms) : new Date()
  return new Date(base.getFullYear(), base.getMonth(), base.getDate())
}

/**
 * One day of the dispatch at a time, with an integrated calendar popover inside the chart toolbar.
 * Keeping the chart mounted across run/day switches lets ECharts morph smoothly instead of remounting.
 */
function Dispatch({
  run,
  results,
  building,
}: {
  run: Experiment | undefined
  results: ExperimentResults
  building: string
}) {
  const rows = useMemo(
    () =>
      building
        ? (((results.buildingChartData ?? {}) as unknown as Record<string, BuildingDispatchPoint[]>)[building] ?? [])
        : ((results.chartData ?? []) as unknown as BuildingDispatchPoint[]),
    [results, building],
  )
  const days = useMemo(() => splitDispatchDays(rows), [rows])
  const [pickedState, setPickedState] = useState<{ runId?: number; day: number }>({ runId: run?.id, day: 0 })
  const picked = pickedState.runId === run?.id ? pickedState.day : 0
  const setPicked = (next: number) => setPickedState({ runId: run?.id, day: next })
  const day = Math.min(picked, Math.max(0, days.length - 1))
  const from = days[day]?.from ?? 0
  const to = days[day]?.to ?? 0
  const points = useMemo(() => rows.slice(from, to), [rows, from, to])
  const labels = useMemo(() => points.map((p, i) => clockOf(p.t || `t${p.timeStep ?? from + i}`)), [points, from])
  // One value axis: state of charge stays on the full result.
  const series = useMemo(() => dispatchPowerSeries(points), [points])

  // Map every dispatch day to a calendar date (parsed from row stamps, or anchored on the run date).
  const dayDates = useMemo(() => {
    if (days.length === 0) return []
    if (days.every((d) => d.date != null)) return days.map((d) => d.date!)
    const anchor = localDateFromIso(run?.completedAt ?? run?.createdAt)
    return days.map((_, i) => new Date(anchor.getFullYear(), anchor.getMonth(), anchor.getDate() + i))
  }, [days, run?.completedAt, run?.createdAt])

  if (points.length === 0) return <EmptyState size="compact" className="m-auto" title="This run stored no dispatch data" />

  const stepMin = run?.metalearnConfig?.secondsPerTimeStep ? formatMinutes(run.metalearnConfig.secondsPerTimeStep / 60) : null

  return (
    <>
      <div className="flex shrink-0 flex-wrap items-center justify-between gap-2 pb-2">
        <div className="flex items-center gap-2 text-xs text-(--text-muted)">
          {building ? <span className="font-medium text-(--text-soft)">{building}</span> : null}
          {building ? <span aria-hidden="true">·</span> : null}
          <span className="tabular-nums">{points.length} samples</span>
          {stepMin ? (
            <>
              <span aria-hidden="true">·</span>
              <span className="tabular-nums">{stepMin}</span>
            </>
          ) : null}
        </div>
        <DispatchCalendar
          days={days}
          dayDates={dayDates}
          selectedIndex={day}
          onSelectIndex={setPicked}
          rows={rows}
          stepLabel={stepMin}
        />
      </div>
      <EnergyTimeSeriesChart
        labels={labels}
        series={series}
        height="100%"
        legendRule={false}
        className="h-full min-h-48 flex-1 rounded-none border-0 bg-transparent p-0"
      />
    </>
  )
}

const NO_RESULT: Record<string, string> = {
  failed: 'The run failed before it produced a result. Open the run to read its log.',
  running: 'The run is still solving. Its chart and figures appear here when it finishes.',
  queued: 'The run is waiting to start. Its chart and figures appear here when it finishes.',
}

function Result({
  site,
  run,
  results,
  resultsError,
  onRetryResults,
  building,
}: {
  site: Site
  run: Experiment | undefined
  results: ExperimentResults | null | undefined
  resultsError: string | null
  onRetryResults: () => void
  building: string
}) {
  return (
    <div className="flex min-h-0 flex-1 flex-col">
      {/* The title keeps a readable width: with no room beside it, the actions go under it. */}
      <header className="flex flex-wrap items-start justify-between gap-x-4 gap-y-2 border-b border-(--border-subtle) px-4 py-3">
        <div className="flex min-w-0 flex-[1_1_16rem] flex-col gap-1">
          <div className="flex min-h-7 flex-wrap items-center gap-x-2.5 gap-y-1">
            <Text as="h2" variant="heading">
              {run ? run.name : site.environment.name}
            </Text>
            {run ? <RunBadge experiment={run} /> : null}
          </div>
          {/* What the plot shows and how to read its sign. With no result the empty state below says so once. */}
          {results ? (
            <Text as="p" size="sm" tone="soft">
              {building ? `Dispatch of ${building}` : 'Dispatch'} in kW. Above zero is grid import and battery charging.
              {' The chart shows one day at a time; the figures below are for the whole run.'}
            </Text>
          ) : null}
        </div>
        <div className="flex shrink-0 items-center gap-2">
          {run ? (
            <Button asChild variant="default" size="sm" className="h-7 px-3">
              <Link
                href={`/optimization/run/${run.id}`}
                animation="none"
                variant="subtle"
                className="text-(--interactive-primary-text) hover:text-(--interactive-primary-text)"
              >
                {results ? 'Open result' : 'Open run'}
              </Link>
            </Button>
          ) : null}
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button variant="outline" size="icon-sm" className="size-7 border-(--border-default) bg-(--surface-bg)" aria-label="More actions">
                <MoreDotsIcon aria-hidden="true" />
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end" className="shadow-none">
              <DropdownMenuItem asChild>
                <Link href={`/environments/${site.environment.id}`} animation="none">
                  Open environment
                </Link>
              </DropdownMenuItem>
              <DropdownMenuItem asChild>
                <Link href="/optimization" animation="none">
                  All runs
                </Link>
              </DropdownMenuItem>
              <DropdownMenuItem asChild>
                <Link href="/optimization/new" animation="none">
                  New experiment
                </Link>
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        </div>
      </header>
      <div className="flex min-h-0 flex-1 flex-col px-4 pt-3 pb-3">
        {run && resultsError != null ? (
          <div className="flex flex-1 items-center justify-center p-8">
            <Alert
              className="w-full max-w-xl"
              variant="danger"
              title="Run result could not be loaded"
              description={resultsError}
              action={
                <Button type="button" variant="outline" size="sm" onClick={onRetryResults}>
                  Retry
                </Button>
              }
            />
          </div>
        ) : run && results === undefined ? (
          chartFallback()
        ) : results ? (
          <div className="flex min-h-0 flex-1 flex-col">
            <Dispatch run={run} results={results} building={building} />
          </div>
        ) : (
          <div className="flex flex-1 items-center justify-center p-8">
            <EmptyState
              size="compact"
              title={run ? 'No result for this run' : 'No optimisation result yet'}
              description={
                run
                  ? (NO_RESULT[run.status] ?? 'This run has no stored result.')
                  : `Run an optimisation on ${site.environment.name}. Its dispatch chart and figures then appear here.`
              }
              action={
                run ? undefined : (
                  <Button asChild variant="outline" size="sm">
                    <Link href="/optimization/new" animation="none" variant="subtle" className="text-(--text-default)">
                      <PlusWorkbenchIcon aria-hidden="true" />
                      New experiment
                    </Link>
                  </Button>
                )
              }
            />
          </div>
        )}
      </div>
    </div>
  )
}

/** The figures close the result: four flat recessed hairline tiles under the chart. */
function Figures({ results }: { results: ExperimentResults | null | undefined }) {
  const items = KPIS.flatMap(({ key, format, ...item }) => {
    const value = results?.metrics?.[key]
    return typeof value === 'number' && Number.isFinite(value) ? [{ ...item, value: format(value) }] : []
  })
  if (items.length === 0) return null
  return (
    <div className="@container shrink-0 border-t border-(--border-subtle) p-3.5">
      <div className={`grid grid-cols-2 gap-2.5 ${items.length === 4 ? '@2xl:grid-cols-4' : '@xl:grid-cols-3'}`}>
        {items.map((item) => (
          <div
            key={item.label}
            className="min-w-0 rounded-lg border border-(--border-subtle) bg-(--surface-subtle) px-3.5 py-2.5"
          >
            <CardStat label={item.label} sublabel={item.sub} value={item.value} />
          </div>
        ))}
      </div>
    </div>
  )
}

// ── Page ──────────────────────────────────────────────────────────────────────

/** Home: the AI bar, then the recent environments and the configuration beside the chosen run's result. */
export function DashboardClient() {
  const { data: session, status } = useSession()
  const router = useRouter()
  const reduceMotion = useReducedMotion()
  const token = session?.user?.accessToken
  const { sites, failed, reload } = useSites(token)
  const [inventoryOpen, setInventoryOpen] = useState(false)
  const [composerActive, setComposerActive] = useState(false)
  const [pickedSite, setPickedSite] = useState<string | null>(null)
  const [pickedRun, setPickedRun] = useState<string | null>(null)
  const [pickedBuilding, setPickedBuilding] = useState<string | null>(null)

  useEffect(() => {
    if (status === 'unauthenticated') router.push('/auth/login')
  }, [status, router])

  const site = sites?.find((s) => String(s.environment.id) === pickedSite) ?? sites?.[0]
  const run = site?.runs.find((r) => String(r.id) === pickedRun) ?? site?.runs[0]
  const { results, error: resultsError, retry: retryResults } = useResults(run?.id, token)
  const buildings = buildingsOf(results)
  const building = buildings.find((name) => name === pickedBuilding) ?? buildings[0] ?? ''

  if (!failed && !sites) return <DashboardSkeleton />

  const showInventory = inventoryOpen && Boolean(token)

  return (
    <div className={HOME_LAYOUT.page} data-testid="dashboard-overview">
      <h1 className="sr-only">Home</h1>
      {/* Smooth ambient backdrop blur behind the AI composer when selected; clicking dismisses focus cleanly. */}
      <div
        aria-hidden="true"
        data-testid="composer-blur-backdrop"
        onClick={() => setComposerActive(false)}
        className={`absolute inset-0 z-20 bg-(--surface-canvas)/60 backdrop-blur-[6px] transition-opacity duration-[200ms] ease-[cubic-bezier(0.16,1,0.3,1)] motion-reduce:transition-none ${
          composerActive ? 'pointer-events-auto opacity-100' : 'pointer-events-none opacity-0'
        }`}
      />
      <div className={`${HOME_LAYOUT.top} relative flex-col items-stretch gap-2.5 lg:flex-row lg:items-start lg:justify-between`}>
        <div className="hidden xl:block xl:w-44 xl:shrink-0" aria-hidden="true" />
        <div className="flex min-w-0 flex-1 justify-center">
          <HomeComposer
            run={failed ? undefined : run}
            siteName={failed ? undefined : site?.environment.name}
            context={failed || !site ? null : [site.environment.name, run && `EXP-${run.id}`, building].filter(Boolean).join(' · ')}
            active={composerActive}
            onActiveChange={setComposerActive}
          />
        </div>
        <div className="flex shrink-0 justify-end xl:w-44">
          <Button
            variant="outline"
            size="sm"
            className="h-7 shrink-0 gap-1.5 whitespace-nowrap border-(--border-default) bg-(--surface-bg) px-2.5 text-xs font-medium text-(--text-soft) shadow-none hover:bg-(--surface-subtle) hover:text-(--text-default) aria-pressed:border-(--interactive-selected-border) aria-pressed:bg-(--interactive-selected-bg) aria-pressed:text-(--accent-text)"
            aria-pressed={inventoryOpen}
            onClick={() => setInventoryOpen((open) => !open)}
          >
            <InventoryWorkbenchIcon className="size-3.5" aria-hidden="true" />
            Workspace inventory
          </Button>
        </div>
      </div>

      {/* Persistent body: keeping the workbench mounted avoids blank flashes and chart remounts when toggling inventory. */}
      <div className="relative flex min-h-0 flex-1 flex-col">
        <div
          aria-hidden={showInventory || undefined}
          inert={showInventory}
          className={`flex min-h-0 flex-1 flex-col transition-[opacity,transform] duration-[200ms] ease-[cubic-bezier(0.16,1,0.3,1)] motion-reduce:transition-none ${
            showInventory ? 'pointer-events-none -translate-y-1.5 scale-[0.992] opacity-0' : 'translate-y-0 scale-100 opacity-100'
          }`}
        >
          {failed ? (
            <div className="flex flex-1 items-center justify-center p-8">
              <Alert
                className="w-full max-w-2xl"
                variant="danger"
                title="Home did not load"
                description="The environments and their runs could not be read from the server."
                action={
                  <Button variant="outline" size="sm" onClick={reload}>
                    Retry
                  </Button>
                }
              />
            </div>
          ) : !site ? (
            <div className="flex flex-1 items-center justify-center p-8">
              <EmptyState
                title="No environments yet"
                description="Create an environment and run an optimisation on it. Its dispatch chart and figures then appear here."
                action={
                  <Button asChild variant="outline" size="sm">
                    <Link href="/environments" animation="none" variant="subtle" className="text-(--text-default)">
                      <PlusWorkbenchIcon aria-hidden="true" />
                      New environment
                    </Link>
                  </Button>
                }
              />
            </div>
          ) : (
            <Tabs
              orientation="vertical"
              value={String(site.environment.id)}
              onValueChange={(id) => {
                setPickedSite(id)
                setPickedRun(null)
                setPickedBuilding(null)
              }}
              className={HOME_LAYOUT.frame}
            >
              <div className={HOME_LAYOUT.rail}>
                <EnvironmentList sites={sites!} />
                <Configuration
                  site={site}
                  run={run}
                  buildings={buildings}
                  building={building}
                  onRun={(id) => {
                    setPickedRun(id)
                    setPickedBuilding(null)
                  }}
                  onBuilding={setPickedBuilding}
                />
              </div>
              <TabsContent value={String(site.environment.id)} className={`mt-0 ${HOME_LAYOUT.main}`}>
                <Result
                  site={site}
                  run={run}
                  results={results}
                  resultsError={resultsError}
                  onRetryResults={retryResults}
                  building={building}
                />
                <Figures results={results} />
              </TabsContent>
            </Tabs>
          )}
        </div>

        <AnimatePresence initial={false}>
          {showInventory && token ? (
            <motion.div
              key="workspace-inventory-overlay"
              initial={reduceMotion ? false : { opacity: 0, y: 10, scale: 0.994 }}
              animate={{ opacity: 1, y: 0, scale: 1 }}
              exit={reduceMotion ? { opacity: 0 } : { opacity: 0, y: 6, scale: 0.994 }}
              transition={reduceMotion ? { duration: 0 } : { duration: 0.2, ease: [0.16, 1, 0.3, 1] }}
              className="look-grid absolute inset-0 z-10 flex min-h-0 flex-col p-2.5 will-change-[opacity,transform]"
            >
              <WorkspaceInventory token={token} onClose={() => setInventoryOpen(false)} />
            </motion.div>
          ) : null}
        </AnimatePresence>
      </div>
    </div>
  )
}
