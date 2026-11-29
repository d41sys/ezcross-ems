'use client'

import dynamic from 'next/dynamic'
import { useCallback, useEffect, useMemo, useState, type ReactNode } from 'react'
import { useRouter } from 'next/navigation'
import { useSession } from 'next-auth/react'
import { ArrowUp, Building2, Layers, MoreHorizontal, Network, Plus, Sparkles, UsersRound, type LucideIcon } from 'lucide-react'

import { useAgent } from '@/components/agent/agent-provider'
import { inferSamplesPerDay } from '@/components/charts/energy-time-series-chart'
import { DashboardSkeleton, HOME_LAYOUT } from '@/components/dashboard/dashboard-skeleton'
import { dispatchPowerSeries, type BuildingDispatchPoint } from '@/components/experiments/results-chart'
import { formatMinutes } from '@/components/forecasting/results/run-data'
import {
  Alert,
  Badge,
  Button,
  CardStat,
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
  EmptyState,
  InputGroup,
  InputGroupAddon,
  InputGroupButton,
  InputGroupInput,
  Link,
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

/** The result of the run on show, read when it is first shown. `undefined` while loading; `null` when there is none. */
function useResults(id: number | undefined, token: string | undefined): ExperimentResults | null | undefined {
  const [cache, setCache] = useState<Record<number, ExperimentResults | null>>({})
  const known = id !== undefined && id in cache
  useEffect(() => {
    if (id === undefined || !token || known) return
    let alive = true
    // A run whose result cannot be read still lists; its panel says there is no result.
    void getExperimentResults(id, token)
      .catch(() => null)
      .then((results) => alive && setCache((current) => ({ ...current, [id]: results })))
    return () => {
      alive = false
    }
  }, [id, token, known])
  return id === undefined ? null : cache[id]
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
const SCOPE_ICONS: Record<string, LucideIcon> = {
  Building: Building2,
  Community: UsersRound,
  'All buildings': Layers,
  'Grid network': Network,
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
      : [{ label: 'Created', value: `${formatDate(e.createdAt)}${isSample(e) ? ', not run' : ''}` }]),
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

// ── Top: the command bar ──────────────────────────────────────────────────────

/** Typing here opens the AI agent pane, which shares this text with its own composer; Enter sends it there. */
function Composer({ run }: { run: Experiment | undefined }) {
  const { draft, setDraft, open, isOpen, send, pending, enqueue } = useAgent()
  const empty = !draft.trim()
  // Same rule as the agent pane's composer: a message typed while one is in flight is queued, and a failed send gives the text back.
  const submit = async () => {
    const text = draft
    if (empty) return
    open()
    setDraft('')
    if (pending) return enqueue(text)
    if (!(await send(text))) setDraft(text)
  }
  return (
    <form
      className="w-full max-w-2xl"
      onSubmit={(event) => {
        event.preventDefault()
        void submit()
      }}
    >
      {/* No shadow and no edge: the bar sits on the same tint as the rail blocks. */}
      <InputGroup className="rounded-xl border-0 bg-(--surface-100) dark:bg-(--surface-subtle)">
        <InputGroupAddon>
          <Sparkles aria-hidden="true" />
        </InputGroupAddon>
        <InputGroupInput
          aria-label="Ask the AI agent"
          placeholder={run ? `Ask the agent about EXP-${run.id}` : 'Ask the agent'}
          value={draft}
          onChange={(event) => {
            setDraft(event.target.value)
            open()
          }}
        />
        <InputGroupAddon align="inline-end" className="pr-1.5">
          {/* The screen's one filled action, and only once there is something to send. While the agent pane is open its own send button is the filled one. */}
          <InputGroupButton type="submit" size="icon" variant={empty || isOpen ? 'ghost' : 'default'} aria-label="Send to the AI agent" disabled={empty}>
            <ArrowUp aria-hidden="true" />
          </InputGroupButton>
        </InputGroupAddon>
      </InputGroup>
    </form>
  )
}

// ── Rail: which environment, and how its run was set up ───────────────────────

const RAIL_LABEL = 'flex h-7 shrink-0 items-center px-2'
// The environments and the configuration are two areas: each its own tinted block with no edge.
// In dark, --surface-100 is the page colour itself, so the blocks take the next step up.
const BLOCK = 'rounded-xl bg-(--surface-100) p-2 dark:bg-(--surface-subtle)'
const shortDate = (time: number) => new Date(time).toLocaleDateString('en-GB', { day: 'numeric', month: 'short' })
const runCount = (site: Site) => (site.runs.length === 0 ? 'no runs yet' : `${site.runs.length} run${site.runs.length === 1 ? '' : 's'}`)

function EnvironmentList({ sites }: { sites: Site[] }) {
  const [all, setAll] = useState(false)
  const shown = all ? sites : sites.slice(0, LIST_ROWS)
  return (
    <section aria-labelledby="environments-heading" className={`flex max-h-[40%] min-h-0 shrink-0 flex-col ${BLOCK}`}>
      <Text as="h2" id="environments-heading" variant="caption" weight="medium" className={RAIL_LABEL}>
        Recent environments
      </Text>
      {/* A fixed share of the rail at most; more rows scroll in here. */}
      <div className="flex min-h-0 flex-1 flex-col overflow-y-auto">
        <TabsList aria-label="Recent environments">
          {shown.map((site) => (
            <TabsTrigger
              key={site.environment.id}
              value={String(site.environment.id)}
              // Read out as one phrase; the visible parts alone would run together.
              aria-label={`${site.environment.name}, ${TYPE_LABELS[site.environment.environment_type]}, ${runCount(site)}${site.runs.length > 0 ? `, last run ${shortDate(lastActivity(site))}` : ''}`}
              className="h-auto flex-col items-stretch gap-0.5 whitespace-normal px-2 py-1.5"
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
const PICKER = 'h-7 w-fit max-w-full justify-self-end -mr-2 gap-1.5 border-0 bg-transparent px-2 shadow-none hover:bg-black/5 dark:hover:bg-white/10'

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
    <section aria-labelledby="configuration-heading" className={`flex min-h-0 flex-1 flex-col overflow-y-auto ${BLOCK}`}>
      <Text as="h2" id="configuration-heading" variant="caption" weight="medium" className={RAIL_LABEL}>
        Configuration
      </Text>
      {run ? (
        <div className={`${FIELDS} items-center gap-y-1 px-2`}>
          <Text size="sm" id="home-run-label">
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
              <Text size="sm" id="home-building-label">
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
      {/* A grey section head parts the two choices from what the run recorded. */}
      {run ? (
        <Text as="h3" variant="caption" weight="medium" className={`${RAIL_LABEL} mt-2`}>
          Run settings
        </Text>
      ) : null}
      {/* One 28px row per field, so the pickers above and the plain values keep one rhythm; a long value wraps from the first line. */}
      <dl className={`${FIELDS} items-baseline gap-y-1 px-2`}>
        {fields.flatMap((field) => [
          <Text as="dt" size="sm" key={field.label}>
            {field.label}
          </Text>,
          <Text as="dd" size="sm" className="flex min-h-7 items-center justify-end py-1 text-right tabular-nums" key={`${field.label}-value`}>
            <span className="break-words">{field.value}</span>
          </Text>,
        ])}
      </dl>
    </section>
  )
}

// ── Main: the result. Its chart, then its figures ─────────────────────────────

/** One building's dispatch when the run has buildings, else the engine's own. A building with no stored series shows none, not the total. */
function Dispatch({ results, building }: { results: ExperimentResults; building: string }) {
  const points = useMemo(
    () =>
      building
        ? (((results.buildingChartData ?? {}) as unknown as Record<string, BuildingDispatchPoint[]>)[building] ?? [])
        : ((results.chartData ?? []) as unknown as BuildingDispatchPoint[]),
    [results, building],
  )
  const labels = useMemo(() => points.map((p, i) => p.t || `t${p.timeStep ?? i}`), [points])
  // One value axis: state of charge stays on the full result.
  const series = useMemo(() => dispatchPowerSeries(points), [points])
  if (points.length === 0) return <EmptyState size="compact" className="m-auto" title="This run stored no dispatch data" />
  return (
    <EnergyTimeSeriesChart
      labels={labels}
      series={series}
      height="100%"
      samplesPerDay={inferSamplesPerDay(labels)}
      legendRule={false}
      className="h-full min-h-48 flex-1 rounded-none border-0 bg-transparent p-0"
    />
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
  building,
}: {
  site: Site
  run: Experiment | undefined
  results: ExperimentResults | null | undefined
  building: string
}) {
  return (
    // 8px on top so the title row sits on the same line as the rail's first label; 16px on the other sides.
    <div className="flex min-h-0 flex-1 flex-col gap-4 px-4 pt-2 pb-4">
      <header className="flex items-start justify-between gap-4">
        <div className="flex min-w-0 flex-col gap-1">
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
              {building ? ' The figures below are for the whole run.' : ''}
            </Text>
          ) : null}
        </div>
        <div className="flex shrink-0 items-center gap-2">
          {run ? (
            <Button asChild variant="secondary" size="sm" className="h-7 px-2.5">
              <Link href={`/optimization/run/${run.id}`} animation="none" variant="subtle" className="text-(--text-default)">
                {results ? 'Open result' : 'Open run'}
              </Link>
            </Button>
          ) : null}
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button variant="ghost" size="icon-sm" className="size-7" aria-label="More actions">
                <MoreHorizontal aria-hidden="true" />
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end">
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
                  New run
                </Link>
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        </div>
      </header>
      {run && results === undefined ? (
        chartFallback()
      ) : results ? (
        <div className="flex min-h-0 flex-1 flex-col">
          <Dispatch results={results} building={building} />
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
                    <Plus aria-hidden="true" />
                    New run
                  </Link>
                </Button>
              )
            }
          />
        </div>
      )}
    </div>
  )
}

/** The figures close the result: a row under the chart, parted by space; two by two on a narrow page. */
function Figures({ results }: { results: ExperimentResults | null | undefined }) {
  const items = KPIS.flatMap(({ key, format, ...item }) => {
    const value = results?.metrics?.[key]
    return typeof value === 'number' && Number.isFinite(value) ? [{ ...item, value: format(value) }] : []
  })
  if (items.length === 0) return null
  return (
    <div className={`grid shrink-0 grid-cols-2 ${items.length === 4 ? 'lg:grid-cols-4' : 'lg:grid-cols-3'}`}>
      {items.map((item) => (
        <div key={item.label} className="p-4">
          <CardStat label={item.label} sublabel={item.sub} value={item.value} />
        </div>
      ))}
    </div>
  )
}

// ── Page ──────────────────────────────────────────────────────────────────────

/** Home: the AI bar, then the recent environments and the configuration beside the chosen run's result. */
export function DashboardClient() {
  const { data: session, status } = useSession()
  const router = useRouter()
  const token = session?.user?.accessToken
  const { sites, failed, reload } = useSites(token)
  const [pickedSite, setPickedSite] = useState<string | null>(null)
  const [pickedRun, setPickedRun] = useState<string | null>(null)
  const [pickedBuilding, setPickedBuilding] = useState<string | null>(null)

  useEffect(() => {
    if (status === 'unauthenticated') router.push('/auth/login')
  }, [status, router])

  const site = sites?.find((s) => String(s.environment.id) === pickedSite) ?? sites?.[0]
  const run = site?.runs.find((r) => String(r.id) === pickedRun) ?? site?.runs[0]
  const results = useResults(run?.id, token)
  const buildings = buildingsOf(results)
  const building = buildings.find((name) => name === pickedBuilding) ?? buildings[0] ?? ''

  if (!failed && !sites) return <DashboardSkeleton />

  return (
    <div className={HOME_LAYOUT.page} data-testid="dashboard-overview">
      <h1 className="sr-only">Home</h1>
      <div className={HOME_LAYOUT.top}>
        <Composer run={failed ? undefined : run} />
      </div>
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
                  <Plus aria-hidden="true" />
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
            <Result site={site} run={run} results={results} building={building} />
            <Figures results={results} />
          </TabsContent>
        </Tabs>
      )}
    </div>
  )
}
