'use client'

/**
 * Demonstrations — Screen B: Setup.
 *
 *   - PageHeader (back link, title), then the environment picker above the panels
 *   - Structure card: environment → buildings → assets, one h-9 row scale, elbow guides aligned
 *     to the icon centres, typed asset icons, sliding hover box
 *   - Configuration column: node header, compact summary strip, then section cards
 *     with the node's editable configuration (the environment stays a summary)
 *   - Run card: locator map, expected impact (empty until a run; live progress; real KPIs of
 *     the finished run), run settings, run action. Running stays on this page.
 */

import { useEffect, useMemo, useState, type ReactNode } from 'react'
import { AnimatePresence, motion, useReducedMotion } from 'framer-motion'
import { useRouter, useSearchParams } from 'next/navigation'
import {
  ArrowUpRight,
  BatteryMedium,
  Building2,
  ChevronDown,
  Flame,
  Gauge,
  Globe,
  Play,
  Plug,
  Sun,
  Zap,
} from '@/components/ui/solar-icons'

import {
  Alert,
  AlertDescription,
  Badge,
  Button,
  Card,
  CardStat,
  Collapse,
  EmptyState,
  FieldLabel,
  FileUpload,
  Input,
  Link,
  PageHeader,
  Progress,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  Spinner,
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
  Text,
  ToggleGroup,
  ToggleGroupItem,
  toast,
  type CardStatTone,
  SlidingHighlight,
} from '@/components/ui'
import { DashboardPageShell } from '@/components/layout'
import { cn } from '@/lib/utils'
import {
  formatCurrency,
  formatDuration,
  formatEnergy,
  formatNumber,
  formatPercent,
  formatPower,
} from '@/lib/formatters'
import {
  createExperiment,
  getEngines,
  getExperiment,
  getExperimentResults,
  getExperiments,
  type Engine,
  type Experiment,
  type ExperimentResults,
} from '@/lib/api/experiments'
import {
  getBuildingAssets,
  getBuildings,
  getEnvironments,
  type Asset,
  type Building,
  type Environment,
} from '@/lib/api/environments'
import { OBJECTIVES, type Objective, type SiteId } from '@/lib/experiments/fixtures'
import { ForecastSourceSelector } from '../shared/ForecastSourceSelector'
import type { ForecastType } from '@/lib/api/forecast-tasks'
import { LocatorMap } from '../shared/LocatorMap'
import { SegControl, InlineHelp } from '../shared/ui'
import { useDemoExperiment } from '../shared/useDemoData'
import { useExperimentsV2, type DataTab } from '../store'
import { LiveLineChart } from '../charts'
import {
  SETUP_CONFIG_PANEL,
  SETUP_GRID,
  SETUP_MAP_HEIGHT,
  SETUP_STICKY,
  SETUP_TREE_INDENT,
  SETUP_TREE_ROW,
} from './setup-layout'

/* ── FadeSwap — crossfade when the tree or the selected node changes ───── */

function FadeSwap({ swapKey, children }: { swapKey: string; children: ReactNode }) {
  const reduceMotion = useReducedMotion()
  return (
    <AnimatePresence initial={false} mode="wait">
      <motion.div
        key={swapKey}
        initial={reduceMotion ? false : { opacity: 0, y: 3 }}
        animate={{ opacity: 1, y: 0 }}
        exit={{ opacity: 0 }}
        transition={reduceMotion ? { duration: 0 } : { duration: 0.12, ease: [0.22, 1, 0.36, 1] }}
      >
        {children}
      </motion.div>
    </AnimatePresence>
  )
}

/* Map an environment to its site pin for the locator map. */
function siteIdForEnv(env: EnvLike | null): SiteId {
  if (!env) return 'innova'
  const name = env.name.toLowerCase()
  if (name.includes('befo')) return 'befo'
  if (name.includes('house') || name.includes('three')) return 'house'
  if (name.includes('cth') || name.includes('chalmers')) return 'cth'
  if (name.includes('bengt')) return 'bengt'
  if (name.includes('thor')) return 'thor'
  if (env.country === 'SE') return 'befo'
  return 'innova'
}

/* ── tree helpers (structure derived from the selected environment) ────── */

type NodeKind = 'ENV' | 'BLDG' | 'ASSET'
interface TreeNode {
  id: string
  label: string
  level: number
  kind: NodeKind
  building?: Building
  buildingName?: string
  asset?: Asset
  /** Buildings of an environment / assets of a building. */
  childCount: number
  /** Last child of its parent: the parent's guide stops at this row's elbow. */
  last: boolean
  /** Per ancestor depth 1…level-1: that ancestor has later siblings, so its guide runs through. */
  rails: boolean[]
}

interface EnvLike {
  id: number
  name: string
  country: string
  buildings: Building[]
}

function buildTree(env: EnvLike | null, assetsByBuilding: Record<number, Asset[]>): TreeNode[] {
  if (!env) return []
  const nodes: TreeNode[] = [
    { id: 'env', label: env.name, level: 0, kind: 'ENV', childCount: env.buildings.length, last: true, rails: [] },
  ]
  env.buildings.forEach((b, bi) => {
    const assets = assetsByBuilding[b.id] ?? []
    const buildingLast = bi === env.buildings.length - 1
    nodes.push({
      id: `b${b.id}`,
      label: b.name,
      level: 1,
      kind: 'BLDG',
      building: b,
      childCount: assets.length,
      last: buildingLast,
      rails: [],
    })
    assets.forEach((a, ai) => {
      nodes.push({
        id: `a${a.id}`,
        label: a.name,
        level: 2,
        kind: 'ASSET',
        buildingName: b.name,
        asset: a,
        childCount: 0,
        last: ai === assets.length - 1,
        rails: [!buildingLast],
      })
    })
  })
  return nodes
}

function AssetGlyph({
  asset,
  className,
  strokeWidth = 1.75,
}: {
  asset: Asset
  className?: string
  strokeWidth?: number
}) {
  const name = asset.name.toLowerCase()
  const type = (asset.asset_type ?? '').toLowerCase()
  if (name.includes('pv') || type.includes('pv') || type.includes('solar')) {
    return <Sun className={className} strokeWidth={strokeWidth} />
  }
  if (name.includes('battery') || type.includes('battery') || name.includes('bess') || type.includes('bess')) {
    return <BatteryMedium className={className} strokeWidth={strokeWidth} />
  }
  if (name.includes('ev') || type.includes('ev') || name.includes('charger')) {
    return <Zap className={className} strokeWidth={strokeWidth} />
  }
  if (name.includes('heat') || type.includes('heat') || name.includes('pump') || type.includes('thermal')) {
    return <Flame className={className} strokeWidth={strokeWidth} />
  }
  return <Plug className={className} strokeWidth={strokeWidth} />
}

/* ── static option sets ───────────────────────────────────────────────── */

const ALLOCATION_OPTIONS = [
  { id: 'stacking', label: 'Value-stacking' },
  { id: 'single', label: 'Single product' },
]
const OBJECTIVE_OPTIONS: { id: Objective; label: string }[] = [
  { id: 'cost', label: 'Cost' },
  { id: 'peak', label: 'Peak' },
  { id: 'co2', label: 'CO₂' },
]
const OBJECTIVE_HINTS: Record<Objective, string> = {
  selfutil: 'Use as much on-site generation as possible.',
  cost: 'Minimise the energy bill over the horizon.',
  peak: 'Flatten the highest grid import peak.',
  co2: 'Minimise emissions of imported grid energy.',
}
const HORIZON_OPTIONS = [
  { id: 'day', label: 'Day-ahead' },
  { id: 'intraday', label: 'Intraday' },
  { id: 'realtime', label: 'Real-time' },
]
const RESOLUTION_OPTIONS = [
  { id: 'hourly', label: 'Hourly' },
  { id: 'min15', label: '15-min' },
]
const DATA_TAB_OPTIONS: { id: DataTab; label: string }[] = [
  { id: 'historical', label: 'Historical' },
  { id: 'api', label: 'API' },
  { id: 'file', label: 'File' },
  { id: 'forecast', label: 'Forecast' },
]
const CARRIER_OPTIONS = [
  { id: 'electricity', label: 'Electricity' },
  { id: 'heat', label: 'Heat' },
]

const labelOf = (options: readonly { id: string; label: string }[], id: string) =>
  options.find((o) => o.id === id)?.label ?? id

/* KPIs a finished run can report, in the order the run card prefers when the run's own
 * KPI list does not decide. */
const RESULT_KPIS: Record<string, { label: string; tone: CardStatTone; format: (v: number) => string }> = {
  cost_saving: { label: 'Cost saving', tone: 'success', format: (v) => formatCurrency(v) },
  peak_reduction_pct: { label: 'Peak reduction', tone: 'violet', format: (v) => formatPercent(v, 1) },
  self_sufficiency_pct: { label: 'Self-sufficiency', tone: 'blue', format: (v) => formatPercent(v, 1) },
  aggregator_margin_eur: { label: 'Margin', tone: 'success', format: (v) => formatCurrency(v) },
  self_consumption_pct: { label: 'Self-consumption', tone: 'yellow', format: (v) => formatPercent(v, 1) },
  grid_import_kwh: { label: 'Grid import', tone: 'default', format: formatEnergy },
  peak_import_kw: { label: 'Peak import', tone: 'violet', format: formatPower },
  pv_generation_kwh: { label: 'PV generation', tone: 'yellow', format: formatEnergy },
  grid_export_kwh: { label: 'Grid export', tone: 'default', format: formatEnergy },
  co2_reduction_kg: { label: 'CO₂ avoided', tone: 'success', format: (v) => `${formatNumber(Math.round(v))} kg` },
  bess_utilisation_pct: { label: 'Battery use', tone: 'blue', format: (v) => formatPercent(v, 1) },
}

/* ── the screen ───────────────────────────────────────────────────────── */

export function SetupPage({ token }: { token: string }) {
  const router = useRouter()
  const searchParams = useSearchParams()
  const cloneId = searchParams?.get('clone') || searchParams?.get('from')
  /** `?run=<id>`: the run started here, so a reload or "back" from its details keeps the result. */
  const runParam = Number.parseInt(searchParams?.get('run') ?? '', 10)
  const [clonedFrom, setClonedFrom] = useState<number | null>(null)

  const [envs, setEnvs] = useState<Environment[]>([])
  const [envsLoading, setEnvsLoading] = useState(true)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [engines, setEngines] = useState<Engine[]>([])
  const [submitting, setSubmitting] = useState(false)
  const [runError, setRunError] = useState<string | null>(null)
  /** The run started from this page; its progress and KPIs show in the run card. */
  const [runId, setRunIdState] = useState<number | null>(Number.isFinite(runParam) ? runParam : null)

  function setRunId(id: number | null) {
    setRunIdState(id)
    const params = new URLSearchParams(searchParams?.toString() ?? '')
    if (id == null) params.delete('run')
    else params.set('run', String(id))
    const query = params.toString()
    router.replace(query ? `?${query}` : '?', { scroll: false })
  }

  const envId = useExperimentsV2((s) => s.envId)
  const setEnvId = useExperimentsV2((s) => s.setEnvId)
  const selId = useExperimentsV2((s) => s.selId)
  const selectNode = useExperimentsV2((s) => s.selectNode)

  const env = useMemo(() => envs.find((e) => e.id === envId) ?? null, [envs, envId])
  const [buildings, setBuildings] = useState<Building[]>([])
  const [assetsByBuilding, setAssetsByBuilding] = useState<Record<number, Asset[]>>({})
  const envWithBuildings = useMemo<EnvLike | null>(
    () => (env ? { id: env.id, name: env.name, country: env.country, buildings } : null),
    [env, buildings],
  )
  const tree = buildTree(envWithBuildings, assetsByBuilding)
  const selNode = tree.find((n) => n.id === selId) ?? tree[0]
  const allAssets = Object.values(assetsByBuilding).flat()
  const assetTotal = allAssets.length

  const [prevEnvId, setPrevEnvId] = useState<number | null>(env?.id ?? null)
  if (prevEnvId !== (env?.id ?? null)) {
    setPrevEnvId(env?.id ?? null)
    if (env == null) {
      setBuildings([])
      setAssetsByBuilding({})
    }
  }

  useEffect(() => {
    if (env == null) return
    let alive = true
    const failed = () => {
      if (alive) setLoadError('Failed to load the buildings and assets of this environment. Reload the page to try again.')
    }
    getBuildings(token, env.id)
      .then(async (rows) => {
        if (!alive) return
        setBuildings(rows)
        setLoadError(null)
        const groups = await Promise.all(
          rows.map(async (b) => {
            const assets = await getBuildingAssets(token, b.id).catch(() => {
              failed()
              return []
            })
            return [b.id, assets] as const
          }),
        )
        if (alive) setAssetsByBuilding(Object.fromEntries(groups))
      })
      .catch(() => {
        if (alive) setBuildings([])
        failed()
      })
    return () => {
      alive = false
    }
  }, [env, token])

  useEffect(() => {
    Promise.all([getEnvironments(token), getEngines(token)])
      .then(([envRows, engineRows]) => {
        setEnvs(envRows)
        setEngines(engineRows)
        // A clone or a restored run picks its own environment (effects below).
        if (envRows.length > 0 && !cloneId && runId == null) {
          useExperimentsV2.getState().setEnvId(envRows[0].id)
        }
      })
      .catch(() => setLoadError('Failed to load environments.'))
      .finally(() => setEnvsLoading(false))
    // Only on load: a later run started here must not reset the environment.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [token, cloneId])

  useEffect(() => {
    if (!cloneId || !token) return
    const idNum = Number.parseInt(cloneId.replace(/^EXP-/, ''), 10)
    if (Number.isNaN(idNum)) return

    getExperiment(idNum, token)
      .then((exp) => {
        setClonedFrom(exp.id)
        if (exp.environmentId) {
          useExperimentsV2.getState().setEnvId(exp.environmentId)
        }
        if (exp.engineId) {
          useExperimentsV2.getState().setSolver(exp.engineId)
        }
      })
      .catch(() =>
        toast.error('The run to copy could not be loaded', {
          description: 'This form shows the default settings, not those of that run. Reload the page to try again.',
        }),
      )
  }, [cloneId, token])

  // A run restored from the URL shows on the environment it ran on.
  useEffect(() => {
    if (runId == null || cloneId || !token) return
    getExperiment(runId, token)
      .then((exp) => {
        if (exp.environmentId) useExperimentsV2.getState().setEnvId(exp.environmentId)
      })
      .catch(() => {})
    // Only on load: later runs are started on the environment already shown.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [cloneId, token])

  useEffect(() => {
    const edId = searchParams.get('electricDemandExperimentId')
    const pvId = searchParams.get('pvGenerationExperimentId')
    const mpId = searchParams.get('marketPriceExperimentId')
    const hdId = searchParams.get('heatDemandExperimentId')

    if (edId) useExperimentsV2.getState().setForecastSource('electricDemandExperimentId', Number(edId))
    if (pvId) useExperimentsV2.getState().setForecastSource('pvGenerationExperimentId', Number(pvId))
    if (mpId) useExperimentsV2.getState().setForecastSource('marketPriceExperimentId', Number(mpId))
    if (hdId) useExperimentsV2.getState().setForecastSource('heatDemandExperimentId', Number(hdId))
  }, [searchParams])

  async function handleRun() {
    if (!env || submitting) return
    setSubmitting(true)
    setRunError(null)
    const s = useExperimentsV2.getState()
    const kpiByObjective: Record<Objective, string[]> = {
      selfutil: ['self_sufficiency_pct', 'self_consumption_pct', 'grid_import_kwh', 'peak_import_kw'],
      cost: ['cost_saving', 'aggregator_margin_eur', 'grid_import_kwh', 'peak_import_kw'],
      peak: ['peak_reduction_pct', 'peak_import_kw', 'grid_import_kwh', 'self_sufficiency_pct'],
      co2: ['self_sufficiency_pct', 'grid_import_kwh', 'grid_export_kwh', 'pv_generation_kwh'],
    }
    const mipGapPct = Number.parseFloat(s.mipGap)
    try {
      const exp = await createExperiment(
        {
          name: `Demo — ${env.name}`,
          environmentId: env.id,
          engineId: s.solver,
          service: 'optimisation',
          datasetId: null,
          algorithmIds: ['metalearn_gurobi_aggregator'],
          kpiIds: kpiByObjective[s.optObj] ?? kpiByObjective.cost,
          optimizationScope: s.allocation === 'single' ? 'building' : 'all',
          weatherSource: s.weather === 'none' ? 'off' : 'open_meteo',
          forecastSources: s.forecastSources,
          forecastSourceExperimentId:
            s.forecastSources.electricDemandExperimentId ||
            s.forecastSources.pvGenerationExperimentId ||
            undefined,
          metalearnConfig: {
            datasetName: 'metalearn_data_15',
            buildings: buildings.map((b) => b.name),
            mipGap: Number.isFinite(mipGapPct) ? mipGapPct / 100 : null,
          },
        },
        token,
      )
      // "View details" opens the results page on its overview tab.
      useExperimentsV2.getState().setResTab('overview')
      setRunId(exp.id)
    } catch {
      setRunError('Could not create the run. Is the worker running?')
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <DashboardPageShell>
      <PageHeader
        title={
          clonedFrom ? (
            <>
              Edit and rerun · <Text as="span" mono>EXP-{clonedFrom}</Text>
            </>
          ) : (
            'New optimization run'
          )
        }
        description="Configure environment parameters, constraints, and optimisation target."
        back={{ href: '/optimization', label: 'Optimization' }}
      />

      {/* Environment picker — sits between the title and the panels */}
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
        <FieldLabel htmlFor="setup-environment" className="whitespace-nowrap">
          Environment
        </FieldLabel>
        <Select
          value={envId != null ? String(envId) : ''}
          onValueChange={(v) => {
            setEnvId(Number(v))
            // A result belongs to the environment it ran on.
            setRunId(null)
            setRunError(null)
          }}
        >
          <SelectTrigger id="setup-environment" aria-label="Environment" className="w-[280px]">
            <SelectValue placeholder={envsLoading ? 'Loading…' : 'Pick an environment'} />
          </SelectTrigger>
          <SelectContent>
            {envs.map((e) => (
              <SelectItem key={e.id} value={String(e.id)}>
                {e.name}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        {envWithBuildings && (
          <Text variant="small" className="whitespace-nowrap">
            {plural(envWithBuildings.buildings.length, 'building')} · {plural(assetTotal, 'asset')} ·{' '}
            <Text as="span" mono>
              {envWithBuildings.country}
            </Text>
          </Text>
        )}
      </div>

      {loadError && (
        <Alert variant="danger" size="compact">
          <AlertDescription>{loadError}</AlertDescription>
        </Alert>
      )}

      <div className={SETUP_GRID}>
        {/* Column 1 — structure tree card */}
        <nav aria-label="Structure" className={cn('min-w-0', SETUP_STICKY)}>
          <Card className="min-[1160px]:flex min-[1160px]:max-h-[calc(100vh-5.5rem)] min-[1160px]:flex-col min-[1160px]:overflow-hidden">
            <div className="flex h-11 shrink-0 items-center justify-between gap-2 border-b border-(--border-subtle) px-4">
              <Text variant="eyebrow">Structure</Text>
              {envWithBuildings && (
                <Text mono size="2xs" tone="muted" className="whitespace-nowrap">
                  {plural(assetTotal, 'asset')}
                </Text>
              )}
            </div>
            <div className="min-h-0 flex-1 overflow-y-auto p-2 look-scroll">
              <FadeSwap swapKey={String(envId ?? 'none')}>
                {tree.length === 0 ? (
                  envsLoading ? (
                    <Text as="div" variant="small" className="flex h-9 items-center gap-2 px-2.5">
                      <Spinner variant="ring" size="xs" />
                      Loading environments…
                    </Text>
                  ) : (
                    <EmptyState
                      size="compact"
                      icon={<Globe className="size-4" />}
                      title={
                        loadError
                          ? 'Environments could not be loaded'
                          : envs.length > 0
                            ? 'No environment picked'
                            : 'No environments found.'
                      }
                    />
                  )
                ) : (
                  <StructureTree tree={tree} selId={selId} onSelect={selectNode} />
                )}
              </FadeSwap>
            </div>
          </Card>
        </nav>

        {/* Column 2 — configuration of the selected node */}
        <div className={SETUP_CONFIG_PANEL}>
          {envWithBuildings && selNode ? (
            <FadeSwap swapKey={`${envWithBuildings.id}:${selNode.id}`}>
              <ConfigPanel
                selNode={selNode}
                token={token}
                env={envWithBuildings}
                assets={allAssets}
                clonedFrom={clonedFrom}
                engines={engines}
              />
            </FadeSwap>
          ) : (
            <EmptyState size="compact" icon={<Globe className="size-4" />} title="Select an environment to configure." />
          )}
        </div>

        {/* Column 3 — run card */}
        <RunPanel
          env={envWithBuildings}
          engines={engines}
          token={token}
          onRun={handleRun}
          submitting={submitting}
          runId={runId}
          runError={runError}
        />
      </div>
    </DashboardPageShell>
  )
}

function plural(n: number, word: string) {
  return `${n} ${word}${n === 1 ? '' : 's'}`
}

/* ── structure tree ───────────────────────────────────────────────────── */

/* Icons sit 20px apart per depth, so every guide lands on its parent's icon centre
 * (18px + 20px × depth). A parent draws its trunk down from under its icon; each child
 * draws a rounded elbow off that trunk and, unless it is the last child, carries the
 * trunk on to the next sibling. Rows touch (no gap), so the segments join up. */
const GUIDE_X = ['left-[17.5px]', 'left-[37.5px]'] as const
const GUIDE = 'pointer-events-none absolute border-(--border-strong)'

function TreeGuides({ node }: { node: TreeNode }) {
  const parentX = GUIDE_X[node.level - 1]
  return (
    <>
      {node.rails.map((through, k) =>
        through ? <span key={k} aria-hidden className={cn(GUIDE, 'inset-y-0 border-l', GUIDE_X[k])} /> : null,
      )}
      {parentX && (
        <>
          <span aria-hidden className={cn(GUIDE, 'top-0 h-1/2 w-2.5 rounded-bl-[6px] border-b border-l', parentX)} />
          {!node.last && <span aria-hidden className={cn(GUIDE, 'top-1/2 bottom-0 border-l', parentX)} />}
        </>
      )}
      {node.childCount > 0 && GUIDE_X[node.level] && (
        <span aria-hidden className={cn(GUIDE, 'top-[calc(50%+10px)] bottom-0 border-l', GUIDE_X[node.level])} />
      )}
    </>
  )
}

function StructureTree({
  tree,
  selId,
  onSelect,
}: {
  tree: TreeNode[]
  selId: string
  onSelect: (id: string) => void
}) {
  return (
    <div role="list" className="relative isolate flex flex-col">
      <SlidingHighlight items="[data-tree-row]" className="rounded-md bg-(--surface-hover)" />
      {tree.map((node) => {
        const active = selId === node.id
        return (
          <div role="listitem" key={node.id}>
            <Button
              type="button"
              variant="bare"
              size="bare"
              data-tree-row=""
              data-kind={node.kind}
              title={node.label}
              onClick={() => onSelect(node.id)}
              aria-current={active ? (node.kind === 'ENV' ? 'page' : 'true') : undefined}
              className={cn(
                SETUP_TREE_ROW,
                'relative justify-start text-left text-sm font-normal active:scale-100',
                'focus-visible:ring-inset focus-visible:ring-offset-0',
                SETUP_TREE_INDENT[node.level],
                active ? 'bg-(--interactive-selected-bg) font-medium text-(--accent-text)' : 'text-(--text-default)',
              )}
            >
              <TreeGuides node={node} />
              {node.kind === 'ENV' && <Globe className="text-(--text-soft)" strokeWidth={1.75} />}
              {node.kind === 'BLDG' && <Building2 className="text-(--text-soft)" strokeWidth={1.75} />}
              {node.asset && (
                <AssetGlyph asset={node.asset} className="text-(--text-soft)" strokeWidth={1.75} />
              )}
              <Text as="span" truncate className="min-w-0 flex-1">
                {node.label}
              </Text>
              <TreeMeta node={node} />
            </Button>
          </div>
        )
      })}
    </div>
  )
}

function TreeMeta({ node }: { node: TreeNode }) {
  let meta: string | null = null
  if (node.kind === 'ENV') meta = `${node.childCount} ${node.childCount === 1 ? 'bldg' : 'bldgs'}`
  else if (node.kind === 'BLDG' && node.childCount) meta = String(node.childCount)
  else if (node.asset && node.asset.capacity_kw > 0) meta = formatPower(node.asset.capacity_kw)
  if (!meta) return null
  return (
    <Text mono size="2xs" tone="muted" className="shrink-0 whitespace-nowrap">
      {meta}
    </Text>
  )
}

/* ── configuration panel building blocks ──────────────────────────────── */

function NodeHeader({ icon, kicker, title, meta }: { icon: ReactNode; kicker: string; title: string; meta: ReactNode }) {
  return (
    <div className="flex items-center gap-4">
      <span aria-hidden="true" className="flex size-5 shrink-0 items-center justify-center text-(--text-soft) [&_svg]:size-5">
        {icon}
      </span>
      <div className="flex min-w-0 flex-col gap-0.5">
        <Text variant="eyebrow">{kicker}</Text>
        <Text as="h2" size="lg" weight="semibold" leading="snug" tone="default" truncate>
          {title}
        </Text>
        <Text variant="small" truncate>
          {meta}
        </Text>
      </div>
    </div>
  )
}

/** One compact row of facts about the node — every cell the same width, hairlines between. */
function SummaryStrip({ items }: { items: { label: string; value: ReactNode; mono?: boolean }[] }) {
  return (
    <Card>
      <dl className="grid grid-cols-1 divide-y divide-(--border-subtle) sm:auto-cols-fr sm:grid-flow-col sm:divide-x sm:divide-y-0">
        {items.map((item) => (
          <div key={item.label} className="flex min-w-0 flex-col gap-1 px-4 py-3">
            <Text as="dt" variant="eyebrow" truncate>
              {item.label}
            </Text>
            <Text as="dd" size="sm" weight="medium" tone="default" mono={item.mono} truncate>
              {item.value}
            </Text>
          </div>
        ))}
      </dl>
    </Card>
  )
}

/** Section card: title + description, then the body. */
function ConfigCard({
  title,
  description,
  aside,
  children,
}: {
  title: string
  description?: string
  aside?: ReactNode
  children: ReactNode
}) {
  return (
    <Card>
      <div className="flex flex-col gap-4 p-5">
        <div className="flex items-start justify-between gap-4">
          <div className="flex min-w-0 flex-col gap-0.5">
            <Text as="h3" size="sm" weight="semibold" tone="default" leading="snug">
              {title}
            </Text>
            {description && (
              <Text variant="small" leading="relaxed">
                {description}
              </Text>
            )}
          </div>
          {aside}
        </div>
        {children}
      </div>
    </Card>
  )
}

/** Read-only facts in a label-over-value grid (two per row). */
function FactGrid({ items }: { items: { label: string; value: ReactNode; mono?: boolean }[] }) {
  return (
    <dl className="grid grid-cols-1 gap-x-6 gap-y-4 sm:grid-cols-2">
      {items.map((item) => (
        <div key={item.label} className="flex min-w-0 flex-col gap-1">
          <Text as="dt" variant="eyebrow" truncate>
            {item.label}
          </Text>
          <Text as="dd" size="sm" weight="medium" tone="default" mono={item.mono} truncate>
            {item.value}
          </Text>
        </div>
      ))}
    </dl>
  )
}

/** Editable prefilled fields (two per row), controlled through the store's `edits` map. */
function EditableFields({
  fields,
}: {
  fields: { key: string; id: string; label: string; defaultVal: string; placeholder?: string }[]
}) {
  const edits = useExperimentsV2((s) => s.edits)
  const setEdit = useExperimentsV2((s) => s.setEdit)
  return (
    <div className="grid grid-cols-1 gap-x-4 gap-y-4 sm:grid-cols-2">
      {fields.map((f) => (
        <Input
          key={f.key}
          id={f.id}
          label={f.label}
          value={edits[f.key] ?? f.defaultVal}
          placeholder={f.placeholder}
          onChange={(e) => setEdit(f.key, e.target.value)}
          inputSize="sm"
          className="text-numeric"
        />
      ))}
    </div>
  )
}

/* ── config panel bodies ──────────────────────────────────────────────── */

function ConfigPanel({
  selNode,
  token,
  env,
  assets,
  clonedFrom,
  engines,
}: {
  selNode: TreeNode
  token: string
  env: EnvLike
  assets: Asset[]
  clonedFrom: number | null
  engines: Engine[]
}) {
  if (selNode.kind === 'ASSET' && selNode.asset) {
    return <AssetBody asset={selNode.asset} buildingName={selNode.buildingName ?? 'Building'} token={token} />
  }
  if (selNode.kind === 'BLDG' && selNode.building) {
    return <BuildingBody building={selNode.building} assetCount={selNode.childCount} token={token} />
  }
  return <EnvBody env={env} assets={assets} token={token} clonedFrom={clonedFrom} engines={engines} />
}

/* ── environment (site) body — a summary; the map lives in the run card ── */

function EnvBody({
  env,
  assets,
  token,
  clonedFrom,
  engines,
}: {
  env: EnvLike
  assets: Asset[]
  token: string
  clonedFrom: number | null
  engines: Engine[]
}) {
  const optObj = useExperimentsV2((s) => s.optObj)
  const allocation = useExperimentsV2((s) => s.allocation)
  const solver = useExperimentsV2((s) => s.solver)
  const mipGap = useExperimentsV2((s) => s.mipGap)
  const horizon = useExperimentsV2((s) => s.horizon)
  const resolution = useExperimentsV2((s) => s.resolution)
  const capacity = assets.reduce((sum, a) => sum + (a.capacity_kw || 0), 0)

  return (
    <div className="flex flex-col gap-6">
      <NodeHeader
        icon={<Globe strokeWidth={1.75} />}
        kicker="Environment"
        title={env.name}
        meta={`Demonstration environment · ${env.country}`}
      />
      <SummaryStrip
        items={[
          { label: 'Country', value: env.country, mono: true },
          { label: 'Buildings', value: env.buildings.length, mono: true },
          { label: 'Assets', value: assets.length, mono: true },
          { label: 'Capacity', value: capacity > 0 ? formatPower(capacity) : '—', mono: true },
        ]}
      />
      <ConfigCard title="Run configuration" description="Set in the run card; the next run uses these settings.">
        <FactGrid
          items={[
            { label: 'Objective', value: labelOf(OBJECTIVES, optObj) },
            { label: 'Allocation', value: labelOf(ALLOCATION_OPTIONS, allocation) },
            { label: 'Solver', value: engines.find((e) => e.id === solver)?.name ?? solver },
            { label: 'MIP gap', value: mipGap, mono: true },
            { label: 'Horizon', value: labelOf(HORIZON_OPTIONS, horizon) },
            { label: 'Resolution', value: labelOf(RESOLUTION_OPTIONS, resolution) },
          ]}
        />
      </ConfigCard>
      {clonedFrom != null && <EnvResultsChart token={token} />}
    </div>
  )
}

/* Latest completed optimisation run — decoration on the site panel, clones only. */
function EnvResultsChart({ token }: { token: string }) {
  const [state, setState] = useState<
    | { status: 'idle' }
    | { status: 'loading' }
    | { status: 'ready'; runId: number; lines: SeriesLine[]; times: string[] }
  >({ status: 'idle' })

  useEffect(() => {
    let cancelled = false
    async function load() {
      setState({ status: 'loading' })
      try {
        const experiments = await getExperiments(token)
        const run = experiments
          .filter((e) => e.service === 'optimisation' && e.status === 'completed')
          .sort((a, b) => Number(new Date(b.createdAt)) - Number(new Date(a.createdAt)))[0]
        if (!run) return
        const results = await getExperimentResults(run.id, token)
        const bData = results.buildingChartData ?? {}
        const lines = Object.entries(bData).map(([name, rows], i) => ({
          name,
          color: ASSET_SERIES_COLORS[i % ASSET_SERIES_COLORS.length],
          values: rows.map((r) => Number(r.netLoad ?? 0)),
          // One line per building: fades would stack into a slab.
          fillOpacity: 0,
        }))
        const times = (Object.values(bData)[0] ?? []).map((r) => String(r.t ?? ''))
        if (cancelled || lines.length === 0) return
        setState({ status: 'ready', runId: run.id, lines, times })
      } catch {
        // Best-effort decoration — panel works without it.
      }
    }
    load()
    return () => {
      cancelled = true
    }
  }, [token])

  if (state.status !== 'ready') return null
  return (
    <ConfigCard
      title="Latest run"
      description="Building net load of the most recent completed optimisation."
      aside={
        <Text mono size="xs" tone="soft" className="whitespace-nowrap">
          EXP-{state.runId}
        </Text>
      }
    >
      <LiveLineChart
        height={180}
        ariaLabel="Building net load of the latest optimisation run"
        lines={state.lines}
        times={state.times}
      />
    </ConfigCard>
  )
}

/* ── building body — demand and data source configuration ─────────────── */

function formatBuildingType(type: string | undefined): string {
  if (!type) return 'Building'
  return type.charAt(0) + type.slice(1).toLowerCase().replace(/_/g, ' ')
}

function BuildingBody({ building, assetCount, token }: { building: Building; assetCount: number; token: string }) {
  const edits = useExperimentsV2((s) => s.edits)
  const setEdit = useExperimentsV2((s) => s.setEdit)
  const carriersKey = `b:${building.id}:carriers`
  const carriers = (edits[carriersKey] ?? 'electricity').split(',')
  const area = building.floor_area_m2 || 0
  const annual = (perM2: number | null) => (area > 0 && perM2 ? `${formatNumber(Math.round(area * perM2))} kWh` : '')
  const typeLabel = formatBuildingType(building.building_type)

  return (
    <div className="flex flex-col gap-6">
      <NodeHeader
        icon={<Building2 strokeWidth={1.75} />}
        kicker="Building"
        title={building.name}
        meta={`${typeLabel} · ${plural(assetCount, 'asset')}`}
      />
      <SummaryStrip
        items={[
          { label: 'Type', value: typeLabel },
          { label: 'Floor area', value: area > 0 ? `${formatNumber(area)} m²` : '—', mono: true },
          { label: 'Assets', value: assetCount, mono: true },
          { label: 'Grid', value: building.connected_to_network ? 'Connected' : 'Off-grid' },
        ]}
      />

      <ConfigCard title="Energy demand" description="Carriers the building draws and the demand the optimiser plans for.">
        <div className="flex flex-col gap-1.5">
          <Text as="span" size="xs" weight="medium" tone="default">
            Carriers
          </Text>
          <ToggleGroup
            type="multiple"
            size="sm"
            aria-label="Carriers"
            value={carriers}
            onValueChange={(next: string[]) => {
              // At least one carrier stays selected.
              if (next.length > 0) setEdit(carriersKey, next.join(','))
            }}
            className="self-start"
          >
            {CARRIER_OPTIONS.map((c) => (
              <ToggleGroupItem key={c.id} value={c.id} className="px-4">
                {c.label}
              </ToggleGroupItem>
            ))}
          </ToggleGroup>
        </div>
        <EditableFields
          fields={[
            {
              key: `b:${building.id}:elec`,
              id: `building-${building.id}-elec`,
              label: 'Annual electricity demand',
              defaultVal: annual(building.electricity_demand_kwh_m2_yr),
            },
            {
              key: `b:${building.id}:elecPeak`,
              id: `building-${building.id}-elec-peak`,
              label: 'Contracted grid capacity',
              defaultVal: '',
              placeholder: 'Not set — e.g. 250 kW',
            },
          ]}
        />
        <Collapse open={carriers.includes('heat')}>
          <EditableFields
            fields={[
              {
                key: `b:${building.id}:heat`,
                id: `building-${building.id}-heat`,
                label: 'Annual heat demand',
                defaultVal: annual(building.heating_demand_kwh_m2_yr),
              },
              {
                key: `b:${building.id}:supplyTemp`,
                id: `building-${building.id}-supply-temp`,
                label: 'Supply temperature',
                defaultVal: '55 °C',
              },
            ]}
          />
        </Collapse>
      </ConfigCard>

      <ConfigCard title="Data source" description="Where the building's electric demand series comes from.">
        <DataSourceTabs token={token} />
      </ConfigCard>
    </div>
  )
}

function DataSourceTabs({ token, role = 'electric_demand' }: { token: string; role?: ForecastType }) {
  const dataTab = useExperimentsV2((s) => s.dataTab)
  const setDataTab = useExperimentsV2((s) => s.setDataTab)
  const uncert = useExperimentsV2((s) => s.uncert)
  const forecastSources = useExperimentsV2((s) => s.forecastSources)
  const setForecastSource = useExperimentsV2((s) => s.setForecastSource)

  const sourceKey =
    role === 'electric_demand'
      ? 'electricDemandExperimentId'
      : role === 'pv_generation'
        ? 'pvGenerationExperimentId'
        : role === 'market_price'
          ? 'marketPriceExperimentId'
          : 'heatDemandExperimentId'

  return (
    <Tabs value={dataTab} onValueChange={(v) => setDataTab(v as DataTab)}>
      <TabsList aria-label="Data source">
        {DATA_TAB_OPTIONS.map((option) => (
          <TabsTrigger key={option.id} value={option.id} size="sm">
            {option.label}
          </TabsTrigger>
        ))}
      </TabsList>

      <TabsContent value="historical" className="mt-4">
        <FactGrid
          items={[
            { label: 'Series', value: 'Metered' },
            { label: 'Origin', value: 'Live from workspace' },
            { label: 'Resolution', value: 'Hourly' },
          ]}
        />
      </TabsContent>

      <TabsContent value="api" className="mt-4">
        <div className="flex flex-col gap-1.5">
          <FieldLabel htmlFor={`api-endpoint-${role}`}>API endpoint</FieldLabel>
          <div className="flex items-center gap-2">
            <Input
              id={`api-endpoint-${role}`}
              placeholder="https://…"
              inputSize="sm"
              className="min-w-0 flex-1"
              disabled
            />
            <Button variant="outline" size="sm" disabled>
              Test connection
            </Button>
          </div>
          <Text variant="caption" leading="relaxed">
            External API polling is not wired yet — use Workspace or Forecast source.
          </Text>
        </div>
      </TabsContent>

      <TabsContent value="file" className="mt-4">
        <FileUpload
          variant="dropzone"
          accept=".csv,.parquet"
          disabled
          dropzoneLabel="File upload is not wired yet"
          inputLabel="Upload demand series"
          hint="Use Workspace or Forecast source to configure this series"
        />
      </TabsContent>

      <TabsContent value="forecast" className="mt-4">
        <ForecastSourceSelector
          role={role}
          token={token}
          selectedId={forecastSources[sourceKey]}
          onSelect={(id) => setForecastSource(sourceKey, id)}
          requireQuantiles={uncert}
        />
      </TabsContent>
    </Tabs>
  )
}

/* ── asset body — operating limits (editable) and data / dispatch ─────── */

function isMeteredAsset(asset: Asset): boolean {
  const name = asset.name.toLowerCase()
  const type = (asset.asset_type ?? '').toLowerCase()
  return name.includes('pv') || type.includes('pv') || type.includes('solar')
}

function getAssetConstraints(asset: Asset): { label: string; defaultVal: string }[] {
  const type = (asset.asset_type ?? '').toLowerCase()
  const name = asset.name.toLowerCase()
  const cap = asset.capacity_kw || 50
  const storage = asset.storage_kwh ?? cap * 2
  const eff = asset.efficiency ? `${Math.round(asset.efficiency * 100)} %` : '92 %'

  if (isMeteredAsset(asset)) {
    return [
      { label: 'Peak capacity', defaultVal: `${cap} kWp` },
      { label: 'Inverter limit', defaultVal: `${cap} kW` },
      { label: 'Tilt / azimuth', defaultVal: '35° / 180°' },
      { label: 'Curtailment', defaultVal: 'Allowed' },
    ]
  }
  if (type.includes('battery') || type.includes('bess') || name.includes('battery') || name.includes('bess')) {
    return [
      { label: 'Energy capacity', defaultVal: `${storage} kWh` },
      { label: 'SoC min / max', defaultVal: '10 % / 90 %' },
      { label: 'Max charge power', defaultVal: `${cap} kW` },
      { label: 'Max discharge power', defaultVal: `${cap} kW` },
      { label: 'Round-trip efficiency', defaultVal: eff },
      { label: 'Initial SoC', defaultVal: '50 %' },
    ]
  }
  if (type.includes('ev') || name.includes('ev') || name.includes('charger')) {
    return [
      { label: 'Max charge power', defaultVal: `${cap > 0 ? cap : 22} kW` },
      { label: 'V2G discharge', defaultVal: 'Disabled' },
      { label: 'Battery capacity', defaultVal: '60 kWh' },
      { label: 'Req. SoC at departure', defaultVal: '80 %' },
      { label: 'Connection window', defaultVal: '18:00–07:00' },
    ]
  }
  if (type.includes('heat_pump') || type.includes('heat') || name.includes('heat pump')) {
    return [
      { label: 'Rated thermal', defaultVal: `${cap > 0 ? cap : 120} kWth` },
      { label: 'COP', defaultVal: '3.4' },
      { label: 'Min / max power', defaultVal: `${Math.round(cap * 0.2)} / ${cap} kW` },
      { label: 'Buffer temp', defaultVal: '40–70 °C' },
      { label: 'Comfort band', defaultVal: '20–23 °C' },
    ]
  }
  if (type.includes('chp') || name.includes('chp')) {
    return [
      { label: 'Electrical capacity', defaultVal: `${cap > 0 ? cap : 250} kWe` },
      { label: 'Heat-to-power ratio', defaultVal: '1.6' },
      { label: 'Min load', defaultVal: '40 %' },
      { label: 'Min up / down time', defaultVal: '2 h' },
      { label: 'Ramp rate', defaultVal: '50 kW/min' },
    ]
  }
  if (type.includes('thermal') || name.includes('thermal')) {
    return [
      { label: 'Storage capacity', defaultVal: `${storage || 600} kWhth` },
      { label: 'Temperature range', defaultVal: '60–95 °C' },
      { label: 'Max charge rate', defaultVal: `${cap || 150} kW` },
      { label: 'Max discharge rate', defaultVal: `${cap || 200} kW` },
    ]
  }
  return [
    { label: 'Capacity rating', defaultVal: `${cap} kW` },
    { label: 'Operating range', defaultVal: '10 % – 100 %' },
    { label: 'Response time', defaultVal: '5 min' },
    { label: 'Availability', defaultVal: '24/7' },
  ]
}

function formatAssetType(asset: Asset): string {
  const type = (asset.asset_type ?? '').toLowerCase()
  const name = asset.name.toLowerCase()
  if (name.includes('pv') || type.includes('pv')) return 'Solar PV'
  if (name.includes('bess') || type.includes('bess') || name.includes('battery')) return 'Battery storage (BESS)'
  if (name.includes('ev') || type.includes('ev')) return 'EV charging station'
  if (name.includes('heat pump') || type.includes('heat_pump')) return 'Heat pump'
  if (name.includes('chp') || type.includes('chp')) return 'Combined heat and power (CHP)'
  if (name.includes('thermal') || type.includes('thermal')) return 'Thermal energy storage'
  if (name.includes('boiler') || type.includes('boiler')) return 'Boiler'
  return asset.asset_type || 'Asset'
}

function AssetBody({ asset, buildingName, token }: { asset: Asset; buildingName: string; token: string }) {
  const isMetered = isMeteredAsset(asset)
  const typeLabel = formatAssetType(asset)
  const rating = asset.capacity_kw > 0 ? `${formatPower(asset.capacity_kw)}${isMetered ? 'p' : ''}` : '—'
  const constraints = useMemo(() => getAssetConstraints(asset), [asset])

  return (
    <div className="flex flex-col gap-6">
      <NodeHeader
        icon={<AssetGlyph asset={asset} strokeWidth={1.75} />}
        kicker="Asset"
        title={asset.name}
        meta={
          <>
            <Text as="span">{typeLabel}</Text> · {buildingName}
          </>
        }
      />
      <SummaryStrip
        items={[
          { label: isMetered ? 'Capacity' : 'Rating', value: rating, mono: true },
          { label: 'Mode', value: isMetered ? 'Metered' : 'Controllable' },
          { label: 'Building', value: buildingName },
        ]}
      />

      <ConfigCard
        title={isMetered ? 'Generation limits' : 'Operating constraints'}
        description={
          isMetered
            ? 'Metered generation — the optimiser can only curtail it within these limits.'
            : 'Controllable device — the optimiser dispatches it within these limits.'
        }
      >
        <EditableFields
          fields={constraints.map((c, i) => ({
            key: `c:${asset.id}:${i}`,
            id: `constraint-${asset.id}-${i}`,
            label: c.label,
            defaultVal: c.defaultVal,
          }))}
        />
      </ConfigCard>

      {isMetered ? (
        <ConfigCard title="Data source" description="Historical generation series or a PV forecast.">
          <DataSourceTabs token={token} role="pv_generation" />
        </ConfigCard>
      ) : (
        <AssetHistoricalChart asset={asset} buildingName={buildingName} token={token} />
      )}
    </div>
  )
}

/* ── asset dispatch chart ─────────────────────────────────────────────── */

type AssetSeriesState =
  | { status: 'idle' }
  | { status: 'loading' }
  | { status: 'no-results' }
  | { status: 'ready'; runId: number; lines: SeriesLine[]; times: string[] }
  | { status: 'error' }

interface SeriesLine {
  name: string
  values: number[]
  color: string
}

const ASSET_SERIES_COLORS = [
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

function findBuildingRows(
  bData: Record<string, Array<Record<string, number | string>>>,
  buildingName: string,
): Array<Record<string, number | string>> {
  if (bData[buildingName]) return bData[buildingName]
  const target = buildingName.toLowerCase()
  for (const [key, rows] of Object.entries(bData)) {
    const k = key.toLowerCase()
    if (k.includes(target) || target.includes(k)) return rows
    const words = target.split(/\s+/).filter((w) => w.length > 2)
    if (words.some((w) => k.includes(w))) return rows
  }
  const allKeys = Object.keys(bData)
  if (allKeys.length === 1 && allKeys[0]) return bData[allKeys[0]]
  return []
}

/**
 * Dispatch card of a controllable asset — plots the optimizer's dispatch for the
 * asset's series from the most recent completed optimisation run in the
 * workspace (the finest granularity the engine emits is per building).
 */
function AssetHistoricalChart({
  asset,
  buildingName,
  token,
}: {
  asset: Asset
  buildingName: string
  token: string
}) {
  const [state, setState] = useState<AssetSeriesState>({ status: 'idle' })

  useEffect(() => {
    let cancelled = false
    async function load() {
      setState({ status: 'loading' })
      try {
        const experiments = await getExperiments(token)
        const run = experiments
          .filter((e) => e.service === 'optimisation' && e.status === 'completed')
          .sort((a, b) => Number(new Date(b.createdAt)) - Number(new Date(a.createdAt)))[0]
        if (!run) {
          if (!cancelled) setState({ status: 'no-results' })
          return
        }
        const results = await getExperimentResults(run.id, token)
        const bData = results.buildingChartData ?? {}
        // Match building name: exact → substring → keyword overlap → single-building fallback
        const rows = findBuildingRows(bData, buildingName)
        const lines: SeriesLine[] = []
        const isPv = isMeteredAsset(asset)
        if (isPv) {
          lines.push({ name: 'PV generation', values: rows.map((r) => Number(r.pv ?? 0)), color: 'var(--series-pv)' })
        } else {
          // Net battery power: + charging, − discharging.
          lines.push({
            name: 'Battery',
            values: rows.map((r) => Number(r.batteryCharge ?? 0) - Math.abs(Number(r.batteryDischarge ?? 0))),
            color: 'var(--series-battery)',
          })
        }
        lines.push({ name: 'Building net load', values: rows.map((r) => Number(r.netLoad ?? 0)), color: 'var(--series-load)' })
        if (cancelled) return
        if (rows.length === 0) {
          setState({ status: 'no-results' })
        } else {
          setState({ status: 'ready', runId: run.id, lines, times: rows.map((r) => String(r.t ?? '')) })
        }
      } catch (err) {
        console.error('[AssetHistoricalChart]', err)
        if (!cancelled) setState({ status: 'error' })
      }
    }
    load()
    return () => {
      cancelled = true
    }
  }, [asset, buildingName, token])

  return (
    <ConfigCard
      title="Latest dispatch"
      description="How the most recent completed run dispatched this asset."
      aside={
        state.status === 'ready' ? (
          <Text mono size="xs" tone="soft" className="whitespace-nowrap">
            EXP-{state.runId}
          </Text>
        ) : undefined
      }
    >
      {(state.status === 'idle' || state.status === 'loading') && (
        <Text as="div" variant="small" className="flex h-9 items-center gap-2" aria-busy>
          <Spinner variant="ring" size="xs" />
          Loading latest dispatch…
        </Text>
      )}
      {state.status === 'no-results' && (
        <EmptyState
          variant="dashed"
          size="compact"
          icon={<Zap className="size-4" />}
          title="No completed optimisation run yet"
          description="Run the schedule to see this asset's dispatch here."
        />
      )}
      {state.status === 'error' && (
        <Alert variant="danger" size="compact">
          <AlertDescription>Could not load dispatch data. Is the API reachable?</AlertDescription>
        </Alert>
      )}
      {state.status === 'ready' && (
        <LiveLineChart height={180} ariaLabel={`Dispatch for ${asset.name}`} lines={state.lines} times={state.times} />
      )}
    </ConfigCard>
  )
}

/* ── run card (map, expected impact, run settings, run action) ─────────── */

function RunPanel({
  env,
  engines,
  token,
  onRun,
  submitting,
  runId,
  runError,
}: {
  env: EnvLike | null
  engines: Engine[]
  token: string
  onRun: () => void
  submitting: boolean
  runId: number | null
  runError: string | null
}) {
  const optObj = useExperimentsV2((s) => s.optObj)
  const setObj = useExperimentsV2((s) => s.setObj)
  const solver = useExperimentsV2((s) => s.solver)
  const setSolver = useExperimentsV2((s) => s.setSolver)
  const allocation = useExperimentsV2((s) => s.allocation)
  const setAllocation = useExperimentsV2((s) => s.setAllocation)
  const horizon = useExperimentsV2((s) => s.horizon)
  const setHorizon = useExperimentsV2((s) => s.setHorizon)
  const resolution = useExperimentsV2((s) => s.resolution)
  const setResolution = useExperimentsV2((s) => s.setResolution)
  const advOpen = useExperimentsV2((s) => s.advOpen)
  const setAdvOpen = useExperimentsV2((s) => s.setAdvOpen)
  const mipGap = useExperimentsV2((s) => s.mipGap)
  const setMipGap = useExperimentsV2((s) => s.setMipGap)

  // Polls the started run until it completes or fails (3 s), then loads its results.
  const run = useDemoExperiment(runId, token)
  const experiment = runId != null && run.experiment?.id === runId ? run.experiment : null
  const inFlight =
    submitting || (runId != null && !run.error && (!experiment || experiment.status === 'queued' || experiment.status === 'running'))

  const activeEngine = engines.find((e) => e.id === 'metalearn')
  const siteId = useMemo(() => siteIdForEnv(env), [env])

  return (
    <aside aria-label="Run" className={cn('min-w-0', SETUP_STICKY)}>
      <Card className="min-[1160px]:flex min-[1160px]:max-h-[calc(100vh-5.5rem)] min-[1160px]:flex-col min-[1160px]:overflow-hidden">
        <div className="min-h-0 flex-1 overflow-y-auto look-scroll">
        {/* Locator map — full bleed across the top, location caption on the map */}
        <div className="relative border-b border-(--border-subtle)">
          <LocatorMap active={siteId} height={SETUP_MAP_HEIGHT} />
          <Badge variant="neutral" mono className="absolute bottom-2.5 left-3">
            Location · {env?.country || 'Europe'}
          </Badge>
        </div>

        {/* Expected impact — empty until a run, then progress, then the run's real KPIs */}
        <section aria-label="Expected impact" className="flex flex-col gap-3 p-5">
          <div className="flex h-5 items-center justify-between gap-3">
            <Text as="h2" variant="eyebrow">
              Expected impact
            </Text>
            {runId != null && (
              <Text mono size="xs" tone="soft" className="whitespace-nowrap">
                EXP-{runId}
              </Text>
            )}
          </div>
          <RunImpact
            runId={runId}
            experiment={experiment}
            results={experiment?.status === 'completed' ? run.results : null}
            loadError={runId == null ? null : experiment ? (experiment.status === 'completed' ? run.resultsError : null) : run.error}
            submitting={submitting}
            runError={runError}
          />
        </section>

        {/* Run settings */}
        <section aria-label="Run settings" className="flex flex-col gap-4 border-t border-(--border-subtle) p-5">
          <div className="flex flex-col gap-1.5">
            <Text as="span" size="xs" weight="medium" tone="default">
              Objective
            </Text>
            <SegControl ariaLabel="Objective" stretch size="sm" value={optObj} onChange={(v) => setObj(v)} options={OBJECTIVE_OPTIONS} />
            <Text variant="caption" leading="relaxed">
              {OBJECTIVE_HINTS[optObj]}
            </Text>
          </div>

          <div className="flex flex-col gap-1.5">
            <div className="flex items-center gap-1.5">
              <Text as="span" size="xs" weight="medium" tone="default">
                Allocation
              </Text>
              <InlineHelp text="Value-stacking shares flexibility across every market product; single product commits it to one product per interval." />
            </div>
            <SegControl ariaLabel="Allocation" stretch size="sm" value={allocation} onChange={setAllocation} options={ALLOCATION_OPTIONS} />
          </div>

          {/* Advanced: solver, MIP gap, horizon, resolution */}
          <div className="flex flex-col">
            <Button
              type="button"
              variant="bare"
              size="bare"
              aria-expanded={advOpen}
              aria-controls="setup-advanced"
              onClick={() => setAdvOpen(!advOpen)}
              className="-mx-2 flex h-9 items-center justify-between gap-3 rounded-md px-2 text-left active:scale-100 hover:bg-(--surface-hover)"
            >
              <Text as="span" size="sm" weight="medium" tone="default">
                Advanced
              </Text>
              <span className="flex min-w-0 items-center gap-2">
                <Text as="span" size="xs" tone="muted" truncate>
                  {labelOf(HORIZON_OPTIONS, horizon)} · {labelOf(RESOLUTION_OPTIONS, resolution)} · {mipGap}
                </Text>
                <ChevronDown
                  aria-hidden
                  className={cn(
                    'size-4 shrink-0 text-(--text-muted) transition-transform duration-200 motion-reduce:transition-none',
                    advOpen && 'rotate-180',
                  )}
                />
              </span>
            </Button>
            {/* Spacing sits on the content, not the collapsing box, so nothing shows while closed. */}
            <Collapse id="setup-advanced" open={advOpen} scrollIntoViewOnOpen>
              <div className="flex flex-col gap-4 pt-3">
                <div className="grid grid-cols-[minmax(0,1fr)_6rem] gap-3">
                  <div className="flex min-w-0 flex-col gap-1.5">
                    <div className="flex items-center gap-1.5">
                      <FieldLabel htmlFor="solver" className="text-xs">
                        Solver
                      </FieldLabel>
                      <InlineHelp text="MILP: exact optimal schedule. Solver list comes from the engines registered in the workspace." />
                    </div>
                    <Select value={solver} onValueChange={setSolver}>
                      <SelectTrigger id="solver" className="min-w-0 text-xs">
                        <SelectValue placeholder={activeEngine ? activeEngine.name : 'Loading…'} />
                      </SelectTrigger>
                      <SelectContent>
                        {engines.map((e) => (
                          <SelectItem key={e.id} value={e.id}>
                            {e.name}
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                  </div>
                  <div className="flex min-w-0 flex-col gap-1.5">
                    <div className="flex items-center gap-1.5">
                      <FieldLabel htmlFor="mipgap" className="text-xs">
                        MIP gap
                      </FieldLabel>
                      <InlineHelp text="How close to the proven optimum before stopping. Smaller = more exact, slower." />
                    </div>
                    <Input
                      id="mipgap"
                      value={mipGap}
                      onChange={(e) => setMipGap(e.target.value)}
                      inputSize="sm"
                      className="text-right text-numeric font-medium"
                    />
                  </div>
                </div>
                <div className="flex flex-col gap-1.5">
                  <Text as="span" size="xs" weight="medium" tone="default">
                    Horizon
                  </Text>
                  <SegControl ariaLabel="Optimisation horizon" stretch size="sm" value={horizon} onChange={setHorizon} options={HORIZON_OPTIONS} />
                </div>
                <div className="flex flex-col gap-1.5">
                  <Text as="span" size="xs" weight="medium" tone="default">
                    Resolution
                  </Text>
                  <SegControl ariaLabel="Time resolution" stretch size="sm" value={resolution} onChange={setResolution} options={RESOLUTION_OPTIONS} />
                </div>
              </div>
            </Collapse>
          </div>
        </section>
        </div>

        {/* Actions */}
        <div className={cn('grid shrink-0 gap-3 border-t border-(--border-subtle) bg-(--surface-bg) p-5', runId != null && 'grid-cols-2')}>
          {runId != null && (
            <Button asChild variant="outline">
              <Link href={`/optimization/run/${runId}`} animation="none">
                View details
                <ArrowUpRight aria-hidden />
              </Link>
            </Button>
          )}
          <Button onClick={onRun} disabled={!env || inFlight} loading={inFlight}>
            {inFlight ? (
              submitting ? 'Creating run…' : 'Running…'
            ) : (
              <>
                <Play aria-hidden className="fill-current" />
                {runId != null ? 'Run again' : 'Run optimisation'}
              </>
            )}
          </Button>
        </div>
      </Card>
    </aside>
  )
}

/** Expected-impact body: placeholder → creating → queued/running progress → KPIs, or the failure. */
function RunImpact({
  runId,
  experiment,
  results,
  loadError,
  submitting,
  runError,
}: {
  runId: number | null
  experiment: Experiment | null
  results: ExperimentResults | null
  loadError: string | null
  submitting: boolean
  runError: string | null
}) {
  if (runError) {
    return (
      <Alert variant="danger" size="compact">
        <AlertDescription>{runError}</AlertDescription>
      </Alert>
    )
  }
  if (submitting) {
    return <RunProgress status="queued" caption="Creating the run…" />
  }
  if (runId == null) {
    return (
      <div className="flex items-center gap-3">
        <Gauge className="size-5 shrink-0 text-(--text-muted)" aria-hidden="true" />
        <div className="flex min-w-0 flex-col gap-0.5">
          <Text size="sm" weight="medium" tone="default">
            No results yet
          </Text>
          <Text variant="caption" leading="relaxed">
            Run the optimisation — its KPIs appear here when it finishes.
          </Text>
        </div>
      </div>
    )
  }
  if (loadError) {
    return (
      <Alert variant="danger" size="compact" description={loadError} action={<RunLink runId={runId} />} />
    )
  }
  if (!experiment || experiment.status === 'queued' || experiment.status === 'running') {
    return (
      <RunProgress
        status={experiment?.status ?? 'queued'}
        value={experiment?.progressPct ?? undefined}
        caption="Optimising — results appear here when the run finishes."
      />
    )
  }
  if (experiment.status === 'failed') {
    return (
      <Alert
        variant="danger"
        size="compact"
        title="The run failed"
        description={experiment.errorMessage ?? 'The worker reported no reason.'}
        action={<RunLink runId={runId} />}
      />
    )
  }

  const metrics = results?.metrics ?? {}
  const keys = [...new Set([...experiment.kpiIds, ...Object.keys(RESULT_KPIS)])]
    .filter((k) => RESULT_KPIS[k] && Number.isFinite(metrics[k]))
    .slice(0, 4)

  return (
    <div className="flex flex-col gap-3">
      <div className="flex items-center justify-between gap-3">
        <Badge status="completed" />
        {experiment.durationSec != null && (
          <Text mono size="xs" tone="soft">
            {formatDuration(experiment.durationSec)}
          </Text>
        )}
      </div>
      {keys.length === 0 ? (
        <Text variant="small" leading="relaxed">
          {results ? 'The run finished without reporting KPIs.' : 'Loading the run’s KPIs…'}
        </Text>
      ) : (
        <div className="grid grid-cols-2">
          {keys.map((k, idx) => (
            <CardStat
              key={k}
              label={RESULT_KPIS[k].label}
              value={RESULT_KPIS[k].format(metrics[k])}
              tone={RESULT_KPIS[k].tone}
              className={cn(
                'min-w-0 py-3',
                idx < keys.length - 2 && 'border-b border-(--border-subtle)',
                idx % 2 === 0 ? 'border-r border-(--border-subtle) pr-3.5' : 'pl-3.5',
              )}
            />
          ))}
        </div>
      )}
    </div>
  )
}

function RunProgress({ status, value, caption }: { status: string; value?: number; caption: string }) {
  return (
    <div className="flex flex-col gap-2.5" aria-live="polite">
      <Badge status={status} className="self-start" />
      <Progress value={value} indeterminate={value == null} size="sm" aria-label="Run progress" />
      <Text variant="caption" leading="relaxed">
        {caption}
      </Text>
    </div>
  )
}

function RunLink({ runId }: { runId: number }) {
  return (
    <Link href={`/optimization/run/${runId}`} size="sm" className="whitespace-nowrap">
      Open EXP-{runId}
    </Link>
  )
}
