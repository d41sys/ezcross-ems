'use client'

import dynamic from 'next/dynamic'
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { useRouter } from 'next/navigation'
import { useSession } from 'next-auth/react'
import {
  ArrowUp,
  Building2,
  CalendarDays,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  FolderKanban,
  Layers,
  Lightbulb,
  MessageSquarePlus,
  MoreHorizontal,
  Network,
  Plus,
  Sparkles,
  UsersRound,
  Zap,
  type LucideIcon,
} from 'lucide-react'

import { AGENT_PROMPT_SUGGESTIONS } from '@/components/agent/agent-composer'
import { useAgent } from '@/components/agent/agent-provider'
import { DashboardSkeleton, HOME_LAYOUT } from '@/components/dashboard/dashboard-skeleton'
import { WorkspaceInventory } from '@/components/dashboard/workspace-inventory'
import { clockOf, sameCalendarDay, splitDispatchDays } from '@/components/dashboard/dispatch-days'
import { dispatchPowerSeries, type BuildingDispatchPoint } from '@/components/experiments/results-chart'
import { formatMinutes } from '@/components/forecasting/results/run-data'
import {
  Alert,
  Badge,
  Button,
  Calendar,
  CardStat,
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
  EmptyState,
  Link,
  Popover,
  PopoverContent,
  PopoverTrigger,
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
  Textarea,
} from '@/components/ui'
import {
  getEnvironments,
  getExperimentResults,
  getExperiments,
  type Environment,
  type Experiment,
  type ExperimentResults,
} from '@/lib/api'
import { shouldSubmitOnEnter } from '@/lib/agent/composer'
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

// ── Top: the AI prompt ────────────────────────────────────────────────────────

interface EnvironmentPromptPreset {
  id: string
  title: string
  subtitle: string
  icon: LucideIcon
  prompt: string
}

const CREATE_ENV_PROMPTS: readonly EnvironmentPromptPreset[] = [
  {
    id: 'lec',
    title: 'Residential energy community',
    subtitle: '4 buildings, PV, EV chargers & shared BESS',
    icon: UsersRound,
    prompt: 'Create a new LEC environment in Eindhoven with 4 residential buildings, rooftop PV, EV chargers, and a shared 100 kWh battery',
  },
  {
    id: 'office',
    title: 'Commercial office building',
    subtitle: '50 kWp PV, 120 kWh BESS & heat pump',
    icon: Building2,
    prompt: 'Create a new building environment in NL for an office with 50 kWp solar PV, a 120 kWh battery, and a heat pump',
  },
  {
    id: 'microgrid',
    title: 'Industrial microgrid',
    subtitle: '200 kWp PV & 500 kWh peak-shaving battery',
    icon: Network,
    prompt: 'Create a new grid network environment in NL with industrial load, 200 kWp PV, and a 500 kWh peak-shaving battery',
  },
  {
    id: 'custom',
    title: 'Custom environment from prompt',
    subtitle: 'Describe your own location, assets & tariffs',
    icon: Plus,
    prompt: 'Create a new environment named ',
  },
]

type ComposerTrayTab = 'all' | 'analyze' | 'create'

/**
 * The prompt to the AI agent: one flat hairline box in the top rail, with a zero-shift floating
 * option palette revealed when selected (offering run analysis prompts and create-environment
 * prompt presets). Focusing or selecting an option never opens the agent pane until submitted.
 */
function Composer({
  run,
  siteName,
  context,
}: {
  run: Experiment | undefined
  siteName?: string
  context: string | null
}) {
  const { draft, setDraft, open, isOpen, send, pending, enqueue, newConversation } = useAgent()
  const wrapperRef = useRef<HTMLDivElement>(null)
  const formRef = useRef<HTMLFormElement>(null)
  const inputRef = useRef<HTMLTextAreaElement>(null)
  // WebKit fires the confirming Enter keydown after `compositionend`; the reset waits a tick.
  const composingRef = useRef(false)
  const [newChat, setNewChat] = useState(false)
  const [failed, setFailed] = useState(false)
  const [trayOpen, setTrayOpen] = useState(false)
  const [trayTab, setTrayTab] = useState<ComposerTrayTab>('all')
  const empty = !draft.trim()

  // Examples name the run on show; with none, they are the agent pane's own examples.
  const prompts = useMemo(
    () =>
      run
        ? [
            `Explain the dispatch of EXP-${run.id}`,
            `What drove the result of EXP-${run.id}?`,
            `Compare EXP-${run.id} with my other runs`,
            `Find peak shaving and battery savings opportunities in EXP-${run.id}`,
            ...(siteName ? [`Forecast next 7 days PV and load for ${siteName}`] : []),
          ]
        : AGENT_PROMPT_SUGGESTIONS,
    [run, siteName],
  )

  // Close the focus option palette on outside pointer-down without blocking internal clicks.
  useEffect(() => {
    if (!trayOpen) return
    const onPointerDown = (event: PointerEvent) => {
      if (wrapperRef.current && !wrapperRef.current.contains(event.target as Node)) {
        setTrayOpen(false)
      }
    }
    document.addEventListener('pointerdown', onPointerDown)
    return () => document.removeEventListener('pointerdown', onPointerDown)
  }, [trayOpen])

  // Grow with the text; the CSS max-height stops it and the field scrolls from there.
  useLayoutEffect(() => {
    const el = inputRef.current
    if (!el) return
    el.style.height = 'auto'
    el.style.height = `${el.scrollHeight}px`
  }, [draft])

  const pickPrompt = (text: string) => {
    setFailed(false)
    setDraft(text)
    setTrayOpen(false)
    requestAnimationFrame(() => {
      const el = inputRef.current
      if (!el) return
      el.focus()
      el.setSelectionRange(text.length, text.length)
    })
  }

  // Same rule as the agent pane's composer: a message typed while one is in flight is queued, and a failed send gives the text back.
  const submit = async () => {
    if (empty) return
    const text = draft
    setFailed(false)
    setTrayOpen(false)
    try {
      // A new chat cannot start under a running turn; the text then joins the current chat's queue.
      if (newChat && !pending) await newConversation()
      setNewChat(false)
      open()
      setDraft('')
      if (pending) return enqueue(text)
      if (await send(text)) return
    } catch {
      // Falls through: the text goes back and the row says it was not sent.
    }
    setDraft(text)
    setFailed(true)
  }

  const showAnalyze = trayTab === 'all' || trayTab === 'analyze'
  const showCreate = trayTab === 'all' || trayTab === 'create'

  return (
    <div ref={wrapperRef} className="relative w-full max-w-2xl">
      <form
        ref={formRef}
        className="flex w-full flex-col rounded-xl border border-(--border-default) bg-(--surface-bg) p-2 shadow-none transition-colors duration-150 focus-within:border-(--accent-background-strong)"
        onSubmit={(event) => {
          event.preventDefault()
          void submit()
        }}
      >
        <div className="flex items-start gap-2 px-1">
          <Sparkles aria-hidden="true" className="mt-2 size-3.5 shrink-0 text-(--accent-text)" />
          <Textarea
            ref={inputRef}
            rows={1}
            aria-label="Ask the AI agent"
            placeholder={run ? `Ask the agent about EXP-${run.id}` : 'Ask the agent'}
            value={draft}
            onFocus={() => setTrayOpen(true)}
            onClick={() => setTrayOpen(true)}
            onChange={(event) => {
              setFailed(false)
              setDraft(event.target.value)
            }}
            onCompositionStart={() => {
              composingRef.current = true
            }}
            onCompositionEnd={() => {
              setTimeout(() => {
                composingRef.current = false
              }, 0)
            }}
            onKeyDown={(event) => {
              const { key, shiftKey, nativeEvent } = event
              if (shouldSubmitOnEnter({ key, shiftKey, isComposing: nativeEvent.isComposing, keyCode: nativeEvent.keyCode }, composingRef.current)) {
                event.preventDefault()
                formRef.current?.requestSubmit()
              } else if (key === 'Escape') {
                if (trayOpen) setTrayOpen(false)
                else if (draft.length === 0) event.currentTarget.blur()
              }
            }}
            className="max-h-36 min-h-0 w-full resize-none overflow-y-auto rounded-none border-0 bg-transparent px-0.5 py-1 leading-6 shadow-none focus-visible:border-0 focus-visible:ring-0"
          />
        </div>
        <div className="mt-1 flex items-center gap-1 border-t border-(--border-subtle) pt-1.5">
          <div className="min-w-0 flex-1 px-1.5" aria-live="polite">
            {failed ? (
              <Text as="p" variant="caption" tone="danger" role="alert" truncate>
                Not sent. Your message is still here.
              </Text>
            ) : pending ? (
              <Text as="p" variant="caption" truncate>
                The agent is working. Sent messages queue.
              </Text>
            ) : context ? (
              <Text as="p" variant="caption" truncate title={context}>
                Viewing <span className="text-(--text-soft)">{context}</span>
              </Text>
            ) : (
              <Text as="p" variant="caption" truncate>
                No run in view
              </Text>
            )}
          </div>
          <Button
            type="button"
            variant="ghost"
            size="sm"
            aria-label="Create new environment with prompt"
            aria-expanded={trayOpen && trayTab === 'create'}
            onMouseDown={(event) => event.preventDefault()}
            onClick={() => {
              if (trayOpen && trayTab === 'create') {
                setTrayOpen(false)
              } else {
                setTrayTab('create')
                setTrayOpen(true)
                inputRef.current?.focus()
              }
            }}
            className={`h-7 shrink-0 gap-1 px-2 font-medium ${
              trayOpen && trayTab === 'create'
                ? 'border border-(--interactive-selected-border) bg-(--interactive-selected-bg) text-(--accent-text)'
                : 'text-(--accent-text) hover:bg-(--interactive-selected-bg)'
            }`}
          >
            <Plus aria-hidden="true" className="size-3.5" />
            <span className="hidden sm:inline">Create env</span>
          </Button>
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button type="button" variant="ghost" size="sm" aria-label="Example prompts" className="h-7 shrink-0 gap-1.5 px-2 font-normal text-(--text-soft)">
                <Lightbulb aria-hidden="true" />
                <span className="hidden sm:inline">Examples</span>
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent
              align="end"
              className="max-w-80 shadow-none"
              onCloseAutoFocus={(event) => {
                // Back to the field, not the trigger: an example is a start for the prompt.
                event.preventDefault()
                inputRef.current?.focus()
              }}
            >
              <DropdownMenuLabel>{run ? `EXP-${run.id} analysis` : 'Suggested prompts'}</DropdownMenuLabel>
              {prompts.map((prompt) => (
                <DropdownMenuItem
                  key={prompt}
                  className="whitespace-normal py-1.5 leading-snug"
                  onSelect={() => {
                    setFailed(false)
                    setDraft(prompt)
                    setTrayOpen(false)
                  }}
                >
                  {prompt}
                </DropdownMenuItem>
              ))}
              <DropdownMenuSeparator />
              <DropdownMenuLabel>Create new environment</DropdownMenuLabel>
              {CREATE_ENV_PROMPTS.map((preset) => (
                <DropdownMenuItem
                  key={preset.id}
                  className="whitespace-normal py-1.5 leading-snug"
                  onSelect={() => {
                    setFailed(false)
                    setDraft(preset.prompt)
                    setTrayOpen(false)
                  }}
                >
                  {preset.title}
                </DropdownMenuItem>
              ))}
            </DropdownMenuContent>
          </DropdownMenu>
          <Button
            type="button"
            variant="ghost"
            size="sm"
            aria-label="New chat"
            aria-pressed={newChat}
            disabled={pending}
            onClick={() => setNewChat((on) => !on)}
            className="h-7 shrink-0 gap-1.5 px-2 font-normal text-(--text-soft) aria-pressed:bg-(--interactive-selected-bg) aria-pressed:text-(--accent-text)"
          >
            <MessageSquarePlus aria-hidden="true" />
            <span className="hidden sm:inline">New chat</span>
          </Button>
          {/* The screen's one filled action, and only once there is something to send. While the agent pane is open its own send button is the filled one. */}
          <Button
            type="submit"
            size="icon-sm"
            variant={empty || isOpen ? 'ghost' : 'default'}
            className="shrink-0"
            aria-label={pending ? 'Queue for the AI agent' : 'Send to the AI agent'}
            aria-keyshortcuts="Enter"
            title="Enter sends, Shift+Enter starts a new line"
            disabled={empty}
          >
            <ArrowUp aria-hidden="true" />
          </Button>
        </div>
      </form>

      {/* Focus-revealed prompt & environment-creation palette: zero layout shift, zero shadow, GPU-composited transition. */}
      <div
        role="region"
        aria-label="AI prompt options"
        aria-hidden={!trayOpen}
        inert={!trayOpen}
        className={`absolute inset-x-0 top-full z-30 mt-1.5 rounded-xl border border-(--border-default) bg-(--surface-bg) p-2.5 shadow-none transition-[opacity,transform] duration-150 ease-[cubic-bezier(0.2,0,0,1)] will-change-[opacity,transform] motion-reduce:transition-none ${
          trayOpen ? 'translate-y-0 opacity-100' : 'pointer-events-none -translate-y-1 opacity-0'
        }`}
      >
        <div className="mb-2 flex items-center justify-between gap-2 border-b border-(--border-subtle) pb-2">
          <div className="flex items-center gap-1" role="group" aria-label="Prompt option categories">
            {(
              [
                { id: 'all', label: 'All options' },
                { id: 'analyze', label: run ? `Analyze EXP-${run.id}` : 'Analyze' },
                { id: 'create', label: 'Create environment' },
              ] as const
            ).map((tab) => (
              <Button
                key={tab.id}
                type="button"
                variant="bare"
                size="bare"
                aria-pressed={trayTab === tab.id}
                onMouseDown={(event) => event.preventDefault()}
                onClick={() => setTrayTab(tab.id)}
                className={`h-6 rounded-md px-2 text-xs font-medium transition-colors duration-150 ${
                  trayTab === tab.id
                    ? 'border border-(--interactive-selected-border) bg-(--interactive-selected-bg) text-(--accent-text)'
                    : 'border border-transparent text-(--text-muted) hover:bg-(--surface-subtle) hover:text-(--text-default)'
                }`}
              >
                {tab.label}
              </Button>
            ))}
          </div>
          <Text variant="caption" className="hidden sm:inline">
            Click to fill · Enter to send
          </Text>
        </div>

        <div className="flex max-h-72 flex-col gap-2.5 overflow-y-auto">
          {showCreate ? (
            <div className="flex flex-col gap-1.5">
              <div className="flex items-center justify-between px-0.5">
                <Text as="p" variant="caption" weight="medium" className="text-(--text-soft)">
                  Create new environment with prompt
                </Text>
                <Badge variant="brand" size="xs">
                  Prompt builder
                </Badge>
              </div>
              <div className="grid gap-1.5 sm:grid-cols-2">
                {CREATE_ENV_PROMPTS.map((preset) => {
                  const Icon = preset.icon
                  return (
                    <Button
                      key={preset.id}
                      type="button"
                      variant="bare"
                      size="bare"
                      onMouseDown={(event) => event.preventDefault()}
                      onClick={() => pickPrompt(preset.prompt)}
                      className="flex h-auto items-start justify-start gap-2.5 rounded-lg border border-(--border-subtle) bg-(--surface-subtle) px-2.5 py-2 text-left transition-colors duration-150 hover:border-(--interactive-selected-border) hover:bg-(--interactive-selected-bg)"
                    >
                      <span className="mt-0.5 flex size-6 shrink-0 items-center justify-center rounded-md border border-(--interactive-selected-border) bg-(--surface-bg) text-(--accent-text)">
                        <Icon className="size-3.5" aria-hidden="true" />
                      </span>
                      <span className="flex min-w-0 flex-1 flex-col gap-0.5">
                        <span className="truncate text-xs font-medium text-(--text-default)">{preset.title}</span>
                        <span className="truncate text-[11px] text-(--text-muted)">{preset.subtitle}</span>
                      </span>
                    </Button>
                  )
                })}
              </div>
            </div>
          ) : null}

          {showAnalyze ? (
            <div className="flex flex-col gap-1">
              <Text as="p" variant="caption" weight="medium" className="px-0.5 text-(--text-soft)">
                {run ? `Quick prompts for EXP-${run.id}` : 'Quick prompts'}
              </Text>
              <div className="flex flex-col gap-1">
                {prompts.map((prompt) => (
                  <Button
                    key={prompt}
                    type="button"
                    variant="bare"
                    size="bare"
                    onMouseDown={(event) => event.preventDefault()}
                    onClick={() => pickPrompt(prompt)}
                    className="flex h-auto w-full items-center justify-start gap-2 rounded-md px-2 py-1.5 text-left text-xs text-(--text-default) transition-colors duration-150 hover:bg-(--surface-subtle)"
                  >
                    <Zap className="size-3 shrink-0 text-(--text-muted)" aria-hidden="true" />
                    <span className="truncate">{prompt}</span>
                  </Button>
                ))}
              </div>
            </div>
          ) : null}
        </div>
      </div>
    </div>
  )
}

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
    <section aria-labelledby="environments-heading" className={`flex max-h-[40%] min-h-0 shrink-0 flex-col ${BLOCK}`}>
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
        <TabsList aria-label="Recent environments">
          {shown.map((site) => (
            <TabsTrigger
              key={site.environment.id}
              value={String(site.environment.id)}
              // Read out as one phrase; the visible parts alone would run together.
              aria-label={`${site.environment.name}, ${TYPE_LABELS[site.environment.environment_type]}, ${runCount(site)}${site.runs.length > 0 ? `, last run ${shortDate(lastActivity(site))}` : ''}`}
              className="h-auto flex-col items-stretch gap-0.5 whitespace-normal border-0 px-2 py-1.5 shadow-none"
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
    <section aria-labelledby="configuration-heading" className={`flex min-h-0 flex-1 flex-col overflow-y-auto ${BLOCK}`}>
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
  const [calendarOpen, setCalendarOpen] = useState(false)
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

  const dayName = (i: number) => days[i]?.title ?? `Day ${i + 1}`
  const selectedDate = dayDates[day]
  const stepMin = run?.metalearnConfig?.secondsPerTimeStep ? formatMinutes(run.metalearnConfig.secondsPerTimeStep / 60) : null
  const pickByDate = (date: Date | undefined) => {
    if (!date) return
    const idx = dayDates.findIndex((d) => sameCalendarDay(d, date))
    if (idx !== -1) {
      setPicked(idx)
      setCalendarOpen(false)
    }
  }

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
        <div
          role="group"
          aria-label="Dispatch day"
          className="inline-flex items-center gap-0.5 rounded-lg border border-(--border-default) bg-(--surface-subtle) p-0.5"
        >
          <Button
            type="button"
            variant="ghost"
            size="icon-sm"
            className="size-6 rounded-md text-(--text-soft) hover:bg-(--surface-bg) hover:text-(--text-default)"
            aria-label="Previous day"
            disabled={day <= 0}
            onClick={() => setPicked(day - 1)}
          >
            <ChevronLeft aria-hidden="true" className="size-3.5" />
          </Button>
          <Popover open={calendarOpen} onOpenChange={setCalendarOpen}>
            <PopoverTrigger asChild>
              <Button
                type="button"
                variant="bare"
                size="bare"
                role="combobox"
                aria-label="Choose day"
                aria-expanded={calendarOpen}
                aria-haspopup="dialog"
                className="inline-flex h-6 items-center gap-1.5 rounded-md border border-(--border-subtle) bg-(--surface-bg) px-2.5 text-xs font-medium tabular-nums text-(--text-default) transition-colors duration-150 hover:border-(--border-default)"
              >
                <CalendarDays aria-hidden="true" className="size-3.5 shrink-0 text-(--accent-text)" />
                <span>{dayName(day)}</span>
                {days.length > 1 ? (
                  <span className="text-[11px] font-normal text-(--text-muted)">
                    {day + 1}/{days.length}
                  </span>
                ) : null}
                <ChevronDown aria-hidden="true" className="size-3 text-(--text-muted)" />
              </Button>
            </PopoverTrigger>
            <PopoverContent align="end" sideOffset={6} className="w-auto p-0 shadow-none">
              <div className="flex items-center justify-between gap-4 border-b border-(--border-subtle) px-3 py-2">
                <Text as="p" size="xs" weight="semibold">
                  Dispatch calendar
                </Text>
                <span className="rounded-md bg-(--surface-subtle) px-1.5 py-0.5 text-[11px] font-medium tabular-nums text-(--text-muted)">
                  {days.length} {days.length === 1 ? 'day' : 'days'}
                </span>
              </div>
              <div className="p-2">
                <Calendar
                  mode="single"
                  selected={selectedDate}
                  defaultMonth={selectedDate}
                  onSelect={pickByDate}
                  disabled={(date) => !dayDates.some((d) => sameCalendarDay(d, date))}
                  className="p-0"
                />
              </div>
              {days.length > 1 ? (
                <div className="flex items-center justify-between gap-2 border-t border-(--border-subtle) px-2.5 py-2">
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    className="h-6 px-2 text-xs text-(--text-soft)"
                    disabled={day === 0}
                    onClick={() => {
                      setPicked(0)
                      setCalendarOpen(false)
                    }}
                  >
                    First day
                  </Button>
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    className="h-6 px-2 text-xs text-(--text-soft)"
                    disabled={day === days.length - 1}
                    onClick={() => {
                      setPicked(days.length - 1)
                      setCalendarOpen(false)
                    }}
                  >
                    Last day
                  </Button>
                </div>
              ) : null}
            </PopoverContent>
          </Popover>
          <Button
            type="button"
            variant="ghost"
            size="icon-sm"
            className="size-6 rounded-md text-(--text-soft) hover:bg-(--surface-bg) hover:text-(--text-default)"
            aria-label="Next day"
            disabled={day >= days.length - 1}
            onClick={() => setPicked(day + 1)}
          >
            <ChevronRight aria-hidden="true" className="size-3.5" />
          </Button>
        </div>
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
  building,
}: {
  site: Site
  run: Experiment | undefined
  results: ExperimentResults | null | undefined
  building: string
}) {
  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <header className="flex items-start justify-between gap-4 border-b border-(--border-subtle) px-4 py-3">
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
                <MoreHorizontal aria-hidden="true" />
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
        {run && results === undefined ? (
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
                      <Plus aria-hidden="true" />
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
    <div className={`grid shrink-0 grid-cols-2 gap-2.5 border-t border-(--border-subtle) p-3.5 ${items.length === 4 ? 'lg:grid-cols-4' : 'lg:grid-cols-3'}`}>
      {items.map((item) => (
        <div key={item.label} className="rounded-lg border border-(--border-subtle) bg-(--surface-subtle) px-3.5 py-2.5">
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
  const [inventoryOpen, setInventoryOpen] = useState(false)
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
      <div className={`${HOME_LAYOUT.top} relative flex-col items-center gap-2 lg:flex-row`}>
        <Button
          variant="outline"
          size="sm"
          className="h-7 gap-1.5 self-end border-(--border-default) bg-(--surface-bg) px-2.5 text-xs font-medium text-(--text-soft) shadow-none hover:bg-(--surface-subtle) hover:text-(--text-default) aria-pressed:border-(--interactive-selected-border) aria-pressed:bg-(--interactive-selected-bg) aria-pressed:text-(--accent-text) lg:absolute lg:top-3 lg:right-3"
          aria-pressed={inventoryOpen}
          onClick={() => setInventoryOpen((open) => !open)}
        >
          <FolderKanban className="size-3.5" aria-hidden="true" />
          Workspace inventory
        </Button>
        <Composer
          run={failed ? undefined : run}
          siteName={failed ? undefined : site?.environment.name}
          context={failed || !site ? null : [site.environment.name, run && `EXP-${run.id}`, building].filter(Boolean).join(' · ')}
        />
      </div>
      {inventoryOpen && token ? (
        <WorkspaceInventory token={token} />
      ) : failed ? (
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
