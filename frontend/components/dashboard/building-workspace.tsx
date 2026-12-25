'use client'

// digires-ds-escape: Experiment panel grid uses custom flex layout; table/form component extraction deferred.
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { useRouter } from 'next/navigation'
import { Building2, ChevronRight, Network, Pencil, Play, Plus, Sparkles, Square, Trash2, X } from '@/components/ui/solar-icons'

import { DashboardCreateScenarioModal, type SimulationDraft, type TargetDemand } from './dashboard-create-scenario-modal'
import {
  COMMUNITY_ALGORITHM,
  DEFAULT_BUILDING_ALGORITHM,
  DashboardRunSimulationModal,
  type RunSimulationConfig,
} from './dashboard-run-simulation-modal'
import {
  Badge,
  Button,
  Checkbox,
  Collapse,
  EmptyState,
  Alert,
  Progress,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  Text,
  Stack,
  SlidingHighlight,
} from '@/components/ui'
import { formatDateTime } from '@/lib/formatters'
import { cn } from '@/lib/utils'
import type { EnvironmentRun } from '@/lib/api'
import type { BuildingProfileSummary } from '@/lib/api/comparisons'
import type { SimulationRow } from '@/types/environment-metadata'
import { buildSimulationRowRunIndex, type SimulationRowRunEntry } from '@/lib/simulation-runs'
import { BATTERY_RESET_EXPLANATION } from '@/lib/visualization-utils'

export type { SimulationRow } from '@/types/environment-metadata'

const emptySimulationRows: SimulationRow[] = []
const noScopes: SimulationScope[] = []
const ALL_TARGETS = 'all'

/** Columns of the experiment table: select, experiment, target, three KPIs, status, algorithm, run, actions (compare/edit/details). */
const ROW_GRID =
  'grid-cols-[20px_minmax(116px,1.35fr)_minmax(92px,0.85fr)_72px_68px_58px_82px_74px_92px_82px]'

/** What an experiment targets: one building, or a community (LEC) of buildings. */
export interface SimulationScope {
  kind: 'building' | 'community'
  id: number
  name: string
  buildingIds: number[]
}

function scopeKey(scope: Pick<SimulationScope, 'kind' | 'id'>): string {
  return `${scope.kind}:${scope.id}`
}

function scopeLabel(scope: SimulationScope): string {
  return scope.kind === 'community' ? `Community · ${scope.name} (${scope.buildingIds.length})` : `Building · ${scope.name}`
}

/** Target stored on a row (`scopeKind`/`scopeId`), or the legacy numeric `buildingId`; null = unassigned legacy row. */
function rowTarget(row: SimulationRow): { kind: SimulationScope['kind']; id: number } | null {
  const id = Number(row.scopeId)
  if ((row.scopeKind === 'building' || row.scopeKind === 'community') && Number.isInteger(id)) {
    return { kind: row.scopeKind, id }
  }
  const legacy = row.buildingId ?? row.building_id
  return typeof legacy === 'number' && Number.isInteger(legacy) ? { kind: 'building', id: legacy } : null
}

/** A row's target as the table shows it; `scope` is set only when it is a building or community of this site. */
interface RowTargetView {
  scope: SimulationScope | null
  kind: SimulationScope['kind'] | null
  name: string
  /** Why the experiment cannot run until its target is chosen again. */
  problem: string | null
}

function describeRowTarget(row: SimulationRow, targets: SimulationScope[]): RowTargetView {
  const target = rowTarget(row)
  if (target) {
    const scope = targets.find((option) => option.kind === target.kind && option.id === target.id) ?? null
    if (scope) return { scope, kind: scope.kind, name: scope.name, problem: null }
    const name = typeof row.scopeName === 'string' && row.scopeName ? row.scopeName : `${target.kind} ${target.id}`
    return { scope: null, kind: target.kind, name, problem: `This ${target.kind} is no longer part of the site.` }
  }
  // Unassigned legacy rows were single-building rows: they belong to the site's building when there is exactly one.
  const buildings = targets.filter((option) => option.kind === 'building')
  if (buildings.length === 1) return { scope: buildings[0], kind: 'building', name: buildings[0].name, problem: null }
  return { scope: null, kind: null, name: 'Unassigned', problem: 'Edit the experiment to choose its target.' }
}

/** The one building or community a selection runs on, or why it cannot run as a single batch. */
function resolveSelectionTarget(
  selected: SimulationRow[],
  views: Map<string, RowTargetView>,
): { scope: SimulationScope | null; blocker: string | null } {
  if (selected.length === 0) return { scope: null, blocker: null }
  const unresolved = selected.filter((row) => !views.get(row.id)?.scope)
  if (unresolved.length > 0) {
    const names = unresolved.map((row) => `“${row.description}”`).join(', ')
    return { scope: null, blocker: `Choose a building or community for ${names} before running.` }
  }
  const scopes = new Map<string, SimulationScope>()
  for (const row of selected) {
    const scope = views.get(row.id)!.scope!
    scopes.set(scopeKey(scope), scope)
  }
  if (scopes.size > 1) {
    const names = [...scopes.values()].map((scope) => `${scope.kind === 'community' ? 'community' : 'building'} ${scope.name}`).join(', ')
    return {
      scope: null,
      blocker: `The selected experiments target different places (${names}). Select experiments of one building or community to run them together.`,
    }
  }
  return { scope: [...scopes.values()][0], blocker: null }
}

/** Years with stored demand of the target's buildings, read again each time the form opens or its target changes. */
function useTargetDemand(
  target: SimulationScope | undefined,
  targets: SimulationScope[],
  loadProfiles: ((buildingId: number) => Promise<BuildingProfileSummary[]>) | undefined,
): TargetDemand | undefined {
  const [loaded, setLoaded] = useState<{ target: SimulationScope; demand: TargetDemand } | null>(null)

  useEffect(() => {
    if (!target || !loadProfiles) return
    let active = true
    Promise.all(
      target.buildingIds.map(async (id) => ({
        name: targets.find((option) => option.kind === 'building' && option.id === id)?.name ?? `building ${id}`,
        years: (await loadProfiles(id)).filter((profile) => profile.kind === 'demand').map((profile) => profile.year),
      })),
    ).then(
      (buildings) => active && setLoaded({ target, demand: { status: 'ready', buildings } }),
      () => active && setLoaded({ target, demand: { status: 'failed' } }),
    )
    return () => {
      active = false
      setLoaded(null)
    }
  }, [target, targets, loadProfiles])

  if (!target || !loadProfiles) return undefined
  return loaded?.target === target ? loaded.demand : { status: 'loading' }
}

function stampScope(row: SimulationRow, scope: SimulationScope): SimulationRow {
  return { ...row, scopeKind: scope.kind, scopeId: scope.id, scopeName: scope.name }
}

function formatPercent(fraction: number | null | undefined): string {
  if (fraction == null || Number.isNaN(fraction)) return '—'
  return `${(fraction * 100).toFixed(1)}%`
}

function formatNumber(value: number | null | undefined, digits = 0): string {
  if (value == null || Number.isNaN(value)) return '—'
  return value.toFixed(digits)
}

/** One table row: a saved run of an experiment, or an experiment that has not run yet. */
interface ExperimentEntry {
  key: string
  rowId: string
  /** Null when the experiment was deleted but its saved run remains. */
  row: SimulationRow | null
  /** Null when the experiment never ran. */
  run: SimulationRowRunEntry | null
  target: RowTargetView
}

const REMOVED_TARGET: RowTargetView = { scope: null, kind: null, name: 'Unknown target', problem: null }

/** Building or community a saved run executed on, read from the metadata snapshot it was started with. */
function describeRunTarget(
  run: EnvironmentRun | undefined,
  fallback: RowTargetView,
  targets: SimulationScope[],
): RowTargetView {
  const stored = run?.input_metadata_snapshot?.scope as Partial<SimulationScope> | undefined
  const kind = stored?.kind
  const id = Number(stored?.id)
  if ((kind !== 'building' && kind !== 'community') || !Number.isInteger(id)) return fallback
  const scope = targets.find((option) => option.kind === kind && option.id === id) ?? null
  return { scope, kind, name: stored?.name || scope?.name || `${kind} ${id}`, problem: null }
}

interface BuildingSimulationPanelProps {
  visualizationHref: string
  /** Target preselected when creating an experiment (e.g. the building open on the canvas); rows of every target are always listed. */
  scope?: SimulationScope
  /** Buildings and communities an experiment can target; each row resolves its own target against these. */
  scopeOptions?: SimulationScope[]
  /** Called with the target the user created an experiment for, so the parent can keep it as the default. */
  onScopeChange?: (scope: SimulationScope) => void
  initialRows?: SimulationRow[]
  initialDraft?: SimulationDraft
  initialRunConfig?: RunSimulationConfig
  environmentRuns?: EnvironmentRun[]
  onClose?: () => void
  onRowsChange?: (rows: SimulationRow[]) => void
  /**
   * Runs one batch. `scope` is derived from the selected rows, which all belong to it and are stamped with it;
   * a selection spanning several targets is never dispatched (the Run button is disabled with an explanation).
   */
  onRunSimulations?: (
    selectedIds: string[],
    rows: SimulationRow[],
    runConfig: RunSimulationConfig,
    scope: SimulationScope,
  ) => Promise<void>
  onHeightChange?: (height: number) => void
  onSelectedRowChange?: (rowId: string | null) => void
  /** Stored profiles of a building; the form uses them to offer years that have data. */
  loadProfiles?: (buildingId: number) => Promise<BuildingProfileSummary[]>
}

const emptyEnvironmentRuns: EnvironmentRun[] = []

export function BuildingSimulationPanel({
  visualizationHref,
  scope,
  scopeOptions = noScopes,
  onScopeChange,
  initialRows = emptySimulationRows,
  initialDraft,
  initialRunConfig,
  environmentRuns = emptyEnvironmentRuns,
  onClose,
  onRowsChange,
  onRunSimulations,
  onHeightChange,
  onSelectedRowChange,
  loadProfiles,
}: BuildingSimulationPanelProps) {
  const router = useRouter()
  const panelRef = useRef<HTMLDivElement | null>(null)
  const [rows, setRows] = useState<SimulationRow[]>(initialRows)
  const [showCreateModal, setShowCreateModal] = useState(false)
  const [showRunModal, setShowRunModal] = useState(false)
  const [editingRowId, setEditingRowId] = useState<string | null>(null)
  const [createTargetKey, setCreateTargetKey] = useState('')
  const [filterKey, setFilterKey] = useState(ALL_TARGETS)
  const [rawSelectedRowIds, setSelectedRowIds] = useState<string[]>([])
  const [rawRunningRowIds, setRunningRowIds] = useState<string[]>([])
  const [isRunning, setIsRunning] = useState(false)
  const [runProgress, setRunProgress] = useState(0)
  const [runError, setRunError] = useState<string | null>(null)
  const [expandedKeys, setExpandedKeys] = useState<string[]>([])
  const [selectedCompareRunIds, setSelectedCompareRunIds] = useState<number[]>([])
  const [runConfig, setRunConfig] = useState<RunSimulationConfig>(
    initialRunConfig ?? { algorithm: 'TROEF Building Model', selectedKpis: ['SC', 'SS', 'BESS', 'FP', 'Cap', 'Cost'] },
  )
  const runIndex = useMemo(() => buildSimulationRowRunIndex(environmentRuns), [environmentRuns])
  const runById = useMemo(() => new Map(environmentRuns.map((run) => [run.id, run] as const)), [environmentRuns])
  const targets = useMemo(
    () => (scopeOptions.length > 0 ? scopeOptions : scope ? [scope] : noScopes),
    [scopeOptions, scope],
  )
  const createTarget = targets.find((option) => scopeKey(option) === createTargetKey)
  const createTargetDemand = useTargetDemand(showCreateModal ? createTarget : undefined, targets, loadProfiles)
  const rowViews = useMemo(
    () => new Map(rows.map((row) => [row.id, describeRowTarget(row, targets)] as const)),
    [rows, targets],
  )
  // Every saved run is its own entry, newest first within its experiment; an experiment without runs is one entry.
  const entries = useMemo(() => {
    const result: ExperimentEntry[] = []
    for (const row of rows) {
      const configTarget = rowViews.get(row.id)!
      const runs = runIndex[row.id] ?? []
      if (runs.length === 0) result.push({ key: `${row.id}:draft`, rowId: row.id, row, run: null, target: configTarget })
      for (const run of runs) {
        result.push({ key: `${row.id}:${run.runId}`, rowId: row.id, row, run, target: describeRunTarget(runById.get(run.runId), configTarget, targets) })
      }
    }
    const known = new Set(rows.map((row) => row.id))
    for (const [rowId, runs] of Object.entries(runIndex)) {
      if (known.has(rowId)) continue
      for (const run of runs) {
        result.push({ key: `${rowId}:${run.runId}`, rowId, row: null, run, target: describeRunTarget(runById.get(run.runId), REMOVED_TARGET, targets) })
      }
    }
    return result
  }, [rows, rowViews, runIndex, runById, targets])
  const activeFilterKey = targets.some((option) => scopeKey(option) === filterKey) ? filterKey : ALL_TARGETS
  const visibleEntries = useMemo(
    () =>
      activeFilterKey === ALL_TARGETS
        ? entries
        : entries.filter((entry) => entry.target.scope != null && scopeKey(entry.target.scope) === activeFilterKey),
    [entries, activeFilterKey],
  )
  const visibleRowIds = useMemo(() => new Set(visibleEntries.map((entry) => entry.rowId)), [visibleEntries])
  const selectedRowIds = useMemo(
    () => rawSelectedRowIds.filter((id) => visibleRowIds.has(id)),
    [rawSelectedRowIds, visibleRowIds],
  )
  const runningRowIds = useMemo(() => {
    const rowIdSet = new Set(rows.map((row) => row.id))
    return rawRunningRowIds.filter((id) => rowIdSet.has(id))
  }, [rawRunningRowIds, rows])
  const runCount = entries.filter((entry) => entry.run).length
  const comparableCount = entries.filter((entry) => entry.run?.comparable).length
  const selection = useMemo(
    () => resolveSelectionTarget(rows.filter((row) => selectedRowIds.includes(row.id)), rowViews),
    [rows, rowViews, selectedRowIds],
  )
  // A community dispatches only through the LEC solver; a building never does.
  const effectiveRunConfig: RunSimulationConfig =
    selection.scope?.kind === 'community'
      ? { ...runConfig, algorithm: COMMUNITY_ALGORITHM }
      : runConfig.algorithm === COMMUNITY_ALGORITHM
        ? { ...runConfig, algorithm: DEFAULT_BUILDING_ALGORITHM }
        : runConfig
  const editingLocked = editingRowId !== null && (runIndex[editingRowId]?.length ?? 0) > 0

  const [prevInitialRows, setPrevInitialRows] = useState(initialRows)
  if (prevInitialRows !== initialRows) {
    setPrevInitialRows(initialRows)
    setRows(initialRows)
  }

  useEffect(() => {
    onSelectedRowChange?.(selectedRowIds[0] ?? null)
  }, [onSelectedRowChange, selectedRowIds])

  const [prevInitialRunConfig, setPrevInitialRunConfig] = useState(initialRunConfig)
  if (prevInitialRunConfig !== initialRunConfig) {
    setPrevInitialRunConfig(initialRunConfig)
    if (initialRunConfig) {
      setRunConfig(initialRunConfig)
    }
  }

  useLayoutEffect(() => {
    const element = panelRef.current
    if (!element || !onHeightChange) return

    const emitHeight = () => {
      const next = Math.round(element.offsetHeight || element.getBoundingClientRect().height)
      if (next > 0) onHeightChange(next)
    }
    emitHeight()

    const observer = new ResizeObserver(emitHeight)
    observer.observe(element)
    return () => observer.disconnect()
  }, [onHeightChange])

  function draftToRowFields(simulation: SimulationDraft, id: string, target: SimulationScope | undefined, base?: SimulationRow): SimulationRow {
    const row: SimulationRow = {
      ...base,
      id,
      description: simulation.description.trim() || `experiment ${id}`,
      year: simulation.year,
      isThermal: simulation.isThermal === 'Yes' ? '1' : '0',
      retrofitPackage: simulation.retrofitPackage.toLowerCase(),
      retrofitParameters: simulation.retrofitParameters,
      pvFactor: Number(simulation.pvFactor || 0).toFixed(2),
      batteryCapacity: Number(simulation.batteryCapacity || 0).toFixed(2),
      batteryScale: Number(simulation.batteryScale || 0).toFixed(2),
      batteryCycle: simulation.batteryCycle || '1',
      batteryUse: Number(simulation.batteryUse || 0).toFixed(2),
      batteryRate: Number(simulation.batteryRate || 0).toFixed(2),
      socMin: Number(simulation.socMin || 0).toFixed(2),
      socMax: Number(simulation.socMax || 0).toFixed(2),
      socLast: Number(simulation.socLast || 0).toFixed(2),
      powerContract: Number(simulation.powerContract || 0).toFixed(2),
      chargeEff: Number(simulation.chargeEff || 0).toFixed(2),
      dischargeEff: Number(simulation.dischargeEff || 0).toFixed(2),
      status: simulation.status.trim() || 'pending',
    }
    return target ? stampScope(row, target) : row
  }

  function openCreateModal() {
    const initial =
      (scope && targets.find((option) => scopeKey(option) === scopeKey(scope))) || (targets.length === 1 ? targets[0] : undefined)
    setEditingRowId(null)
    setCreateTargetKey(initial ? scopeKey(initial) : '')
    setShowCreateModal(true)
  }

  function openEditModal(row: SimulationRow) {
    const target = rowViews.get(row.id)?.scope
    setEditingRowId(row.id)
    setCreateTargetKey(target ? scopeKey(target) : '')
    setShowCreateModal(true)
  }

  function handleCreateSimulation(simulation: SimulationDraft) {
    const target = createTarget

    if (editingRowId !== null) {
      const nextRows = rows.map((row) =>
        row.id === editingRowId ? draftToRowFields(simulation, row.id, target, row) : row,
      )
      setRows(nextRows)
      setEditingRowId(null)
      onRowsChange?.(nextRows)
      return
    }

    const nextId = String(Math.max(0, ...rows.map((row) => Number(row.id) || 0)) + 1)
    const nextRows = [...rows, draftToRowFields(simulation, nextId, target)]
    setRows(nextRows)
    setSelectedRowIds([nextId])
    onRowsChange?.(nextRows)
    if (target) onScopeChange?.(target)
  }

  function handleDeleteSelected() {
    if (selectedRowIds.length === 0) return

    const nextRows = rows.filter((row) => !selectedRowIds.includes(row.id))
    setRows(nextRows)
    setSelectedRowIds([])
    onRowsChange?.(nextRows)
  }

  function stopRunning() {
    // Stop following the run — the backend job continues.
    // onRunSimulations (if in flight) will resolve/reject on its own and
    // the finally block will clean up state normally.
    setRunProgress(0)
    setRunningRowIds([])
    setIsRunning(false)
    setRunError(null)
    setShowRunModal(false)
  }

  async function handleRunSelected() {
    const runScope = selection.scope
    if (!runScope || selectedRowIds.length === 0 || isRunning) return

    const completedRows = rows.map((row) => (
      selectedRowIds.includes(row.id)
        ? stampScope({ ...row, status: 'completed' }, runScope)
        : row
    ))
    setRunningRowIds(selectedRowIds)
    setRunProgress(15)
    setRunError(null)
    setIsRunning(true)
    setShowRunModal(false)

    try {
      if (onRunSimulations) {
        await onRunSimulations(selectedRowIds, completedRows, effectiveRunConfig, runScope)
      } else {
        // Standalone fallback (no backend integration): navigate with selected IDs
        setRows(completedRows)
        onRowsChange?.(completedRows)
        const params = new URLSearchParams()
        params.set('primary', selectedRowIds[0] ?? '')
        if (selectedRowIds[1]) params.set('secondary', selectedRowIds[1])
        router.push(`${visualizationHref}?${params.toString()}`)
      }
    } catch (err) {
      const message = err instanceof Error ? err.message : 'Run failed'
      setRunError(message)
    } finally {
      setRunProgress(0)
      setRunningRowIds([])
      setIsRunning(false)
    }
  }

  function toggleExpansion(key: string) {
    setExpandedKeys((current) =>
      current.includes(key)
        ? current.filter((value) => value !== key)
        : [...current, key],
    )
  }

  function toggleCompareRun(runId: number) {
    setSelectedCompareRunIds((current) =>
      current.includes(runId)
        ? current.filter((value) => value !== runId)
        : [...current, runId],
    )
  }

  function formatRunTime(value: string | null): string {
    const formatted = formatDateTime(value)
    return formatted === '—' ? 'No run yet' : formatted
  }

  function renderConfiguration(row: SimulationRow, community: boolean) {
    if (community) {
      return (
        <Text size="xs" tone="soft" className="mb-2.5 rounded-[8px] border border-(--border-subtle) bg-(--surface-subtle)/50 px-3.5 py-2.5">
          Year {row.year}. PV and batteries come from the buildings, the limit from the community’s transformer.
        </Text>
      )
    }
    return (
      <div className="mb-2.5 grid gap-3 rounded-[8px] border border-(--border-subtle) bg-(--surface-subtle)/50 px-3.5 py-2.5 text-xs md:grid-cols-2">
        <div>
          <Text as="span" variant="eyebrow" className="text-[11px] text-(--text-muted)">Configuration</Text>
          <div className="mt-1.5 grid grid-cols-2 gap-x-4 gap-y-1 text-xs text-(--text-soft) [&>span:nth-child(even)]:text-numeric [&>span:nth-child(even)]:text-(--text-default)">
            <Text as="span">Retrofit package</Text>
            <Text as="span" className="text-right capitalize">{row.retrofitPackage}</Text>
            <Text as="span">Retrofit params</Text>
            <Text as="span" className="truncate text-right">{row.retrofitParameters || '—'}</Text>
            <Text as="span">Battery rate</Text>
            <Text as="span" className="text-right">{row.batteryRate}</Text>
            <Text as="span">SoC window</Text>
            <Text as="span" className="text-right">{row.socMin} – {row.socMax}</Text>
          </div>
        </div>
        <div>
          <Text as="span" variant="eyebrow" className="text-[11px] text-(--text-muted)">Parameters</Text>
          <div className="mt-1.5 grid grid-cols-2 gap-x-4 gap-y-1 text-xs text-(--text-soft) [&>span:nth-child(even)]:text-numeric [&>span:nth-child(even)]:text-(--text-default)">
            <Text as="span">Battery scale</Text>
            <Text as="span" className="text-right">{row.batteryScale}</Text>
            <Text as="span">Battery cycle</Text>
            <Text as="span" className="text-right">{row.batteryCycle}</Text>
            <Text as="span">Charge eff.</Text>
            <Text as="span" className="text-right">{row.chargeEff}</Text>
            <Text as="span">Discharge eff.</Text>
            <Text as="span" className="text-right">{row.dischargeEff}</Text>
          </div>
        </div>
      </div>
    )
  }

  const editingRow = editingRowId !== null ? rows.find((row) => row.id === editingRowId) : undefined

  return (
    <>
      <div
        ref={panelRef}
        className="overflow-hidden rounded-xl border border-(--border-default) bg-(--surface-bg) shadow-none"
      >
        {isRunning ? (
          <div className="border-b border-(--success-border) bg-(--success-surface) px-4 py-3">
            <Stack direction="row" align="start" gap={3}>
              <div className="flex size-8 shrink-0 items-center justify-center rounded-[8px] border border-(--success-border) bg-(--surface-bg) text-(--success-solid)">
                <Sparkles className="size-4 animate-status-dot motion-reduce:animate-none" />
              </div>
              <div className="min-w-0 flex-1">
                <Stack direction="row" align="center" gap={2}>
                  <Text as="span" className="animate-status-text text-xs font-semibold">
                    Running {runningRowIds.length} experiment{runningRowIds.length === 1 ? '' : 's'}
                  </Text>
                  <span className="inline-flex items-center gap-0.5" aria-hidden="true">
                    <span className="animate-status-dot size-1.5 rounded-full bg-(--success-solid)" />
                    <span className="animate-status-dot size-1.5 rounded-full bg-(--success-solid)" style={{ animationDelay: '150ms' }} />
                    <span className="animate-status-dot size-1.5 rounded-full bg-(--success-solid)" style={{ animationDelay: '300ms' }} />
                  </span>
                </Stack>
                <Text size="xs" tone="soft" className="mt-0.5">
                  Preparing the selected configuration, launching the optimization flow, and opening visualization with the results.
                </Text>
                {/* Indeterminate progress bar — driven by real backend status via runProgress */}
                <Progress value={Math.max(runProgress, 8)} variant="success" size="sm" className="mt-2.5" aria-hidden="true" />
                <div className="mt-1 flex items-center justify-between text-xs font-medium">
                  <Text as="span" size="xs" className="text-(--text-soft)">
                    {runProgress >= 50 ? 'Running…' : 'Queued…'}
                  </Text>
                  <Text as="span" size="xs" className="text-numeric text-(--success-foreground)">{Math.round(runProgress)}%</Text>
                </div>
              </div>
            </Stack>
          </div>
        ) : runError ? (
          <div className="px-4 pt-3">
            <Alert variant="danger" size="compact" description={`Run failed: ${runError}`} />
          </div>
        ) : null}

        <div className="flex items-center justify-between gap-3 border-b border-(--border-subtle) px-4 py-3">
          <div className="flex min-w-0 items-center gap-2.5">
            <Text as="h2" size="sm" weight="semibold" className="shrink-0 text-(--text-default)">Experiments</Text>
            {rows.length > 0 || runCount > 0 ? (
              <span className="shrink-0 rounded-[5px] bg-(--surface-subtle) px-2 py-0.5 text-[11px] font-medium tabular-nums text-(--text-muted)">
                {rows.length} experiment{rows.length === 1 ? '' : 's'} · {runCount} run{runCount === 1 ? '' : 's'}
              </span>
            ) : (
              <Text size="xs" tone="muted" truncate className="hidden sm:inline">
                Each experiment targets a building or community
              </Text>
            )}
          </div>
          <div className="flex min-h-7 shrink-0 items-center justify-end gap-1.5">
            {targets.length > 1 && rows.length > 0 ? (
              <Select value={activeFilterKey} onValueChange={setFilterKey}>
                <SelectTrigger aria-label="Filter experiments by target" className="w-fit min-w-44 text-xs">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value={ALL_TARGETS}>All targets</SelectItem>
                  {targets.map((option) => (
                    <SelectItem key={scopeKey(option)} value={scopeKey(option)}>
                      {scopeLabel(option)}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            ) : null}
            {comparableCount >= 2 ? (
              <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={selectedCompareRunIds.length < 2}
                onClick={() => {
                  const params = new URLSearchParams()
                  selectedCompareRunIds.forEach((runId) => params.append('runId', String(runId)))
                  router.push(`${visualizationHref.replace('/visualization', '/compare')}?${params.toString()}`)
                }}
              >
                Compare selected
              </Button>
            ) : null}
            {selectedRowIds.length > 0 ? (
              <Button
                type="button"
                onClick={handleDeleteSelected}
                variant="ghost"
                size="sm"
                className="text-(--danger-foreground) hover:bg-(--danger-surface) hover:text-(--danger-foreground)"
                aria-label="Delete experiment"
              >
                <Trash2 aria-hidden="true" />
                Delete
              </Button>
            ) : null}
            <Button
              type="button"
              onClick={openCreateModal}
              variant="outline"
              size="sm"
              className="border-(--border-default) bg-(--surface-bg)"
              disabled={targets.length === 0}
            >
              <Plus aria-hidden="true" />
              New experiment
            </Button>
            {/* The one filled action of the panel, and only once there is something to run or stop. */}
            {selectedRowIds.length > 0 || isRunning ? (
              <Button
                type="button"
                onClick={() => {
                  if (isRunning) {
                    stopRunning()
                    return
                  }
                  setShowRunModal(true)
                }}
                variant={isRunning ? 'destructive' : 'default'}
                size="sm"
                disabled={!isRunning && selection.scope === null}
              >
                {isRunning ? (
                  <>
                    <Square className="size-3" fill="currentColor" aria-hidden="true" />
                    Stop following
                  </>
                ) : (
                  <>
                    <Play aria-hidden="true" />
                    {`Run ${selectedRowIds.length} experiment${selectedRowIds.length === 1 ? '' : 's'}`}
                  </>
                )}
              </Button>
            ) : null}
            {onClose && (
              <Button
                type="button"
                onClick={onClose}
                variant="ghost"
                size="icon-sm"
                className="text-(--text-muted) hover:text-(--text-default) [&_svg]:size-3.5"
                aria-label="Close"
                title="Close experiments"
              >
                <X aria-hidden="true" />
              </Button>
            )}
          </div>
        </div>

        {selection.blocker ? (
          <div className="px-4 pt-3">
            <Alert variant="warning" size="compact" description={selection.blocker} />
          </div>
        ) : null}
        {targets.length === 0 && visibleEntries.length > 0 ? (
          <div className="px-4 pt-3">
            <Alert variant="info" title="No building or community yet" description="Add a building on the map, then assign a target before running these experiments." />
          </div>
        ) : null}

        <div className="p-3.5">
          {visibleEntries.length === 0 ? (
            <div className="rounded-lg border border-dashed border-(--border-subtle) py-6">
              <EmptyState
                size="compact"
                icon={<Play />}
                title={
                  targets.length === 0
                    ? 'No building or community yet'
                    : rows.length > 0
                      ? 'No experiments for this target'
                      : 'No experiments yet'
                }
                description={
                  targets.length === 0
                    ? 'Add a building to the site to create experiments.'
                    : rows.length > 0
                      ? 'Choose another target, or create an experiment for this one.'
                      : scope
                        ? `Create an experiment for ${scope.name} to see it here.`
                        : 'Create an experiment for a building or community to see it here.'
                }
                className="min-h-32"
              />
            </div>
          ) : (
            <div className="overflow-x-auto rounded-md border border-(--border-subtle) bg-(--surface-bg) [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
              <div className="flex min-w-[780px] flex-col">
                <div
                  className={cn(
                    'grid items-center gap-1.5 border-b border-(--border-subtle) bg-(--surface-subtle)/60 px-3 py-2 text-[11px] font-medium text-(--text-muted)',
                    ROW_GRID,
                  )}
                >
                  <span><span className="sr-only">Select</span></span>
                  <span>Experiment</span>
                  <span>Target</span>
                  <span className="leading-tight text-right">Self consumption</span>
                  <span className="leading-tight text-right">Self sufficiency</span>
                  <span className="leading-tight text-right">Energy cost</span>
                  <span>Status</span>
                  <span>Algorithm</span>
                  <span>Run</span>
                  <span className="text-right">Actions</span>
                </div>
                <div className="max-h-[260px] overflow-y-auto px-1 py-1 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
                  <div className="relative isolate flex flex-col gap-0.5">
                    <SlidingHighlight items="[data-sim-row]" className="rounded-md bg-(--surface-hover)" />
                    {visibleEntries.map((entry) => {
                      const { row, run, target: view } = entry
                      const description = row?.description ?? `Removed experiment ${entry.rowId}`
                      const label = run && (row === null || (runIndex[entry.rowId]?.length ?? 0) > 1) ? `${description} (run ${run.runId})` : description
                      const isSelected = selectedRowIds.includes(entry.rowId)
                      const isRowRunning = runningRowIds.includes(entry.rowId)
                      const isExpanded = expandedKeys.includes(entry.key)
                      const toggleSelection = () => {
                        setSelectedRowIds((current) => (
                          current.includes(entry.rowId)
                            ? current.filter((id) => id !== entry.rowId)
                            : [...current, entry.rowId]
                        ))
                      }

                      return (
                        <div key={entry.key}>
                          <div
                            data-sim-row=""
                            onClick={row ? toggleSelection : undefined}
                            role={row ? 'button' : undefined}
                            tabIndex={row ? 0 : undefined}
                            aria-label={row ? `Select experiment ${label}` : undefined}
                            aria-pressed={row ? isSelected : undefined}
                            onKeyDown={row ? (event) => {
                              if (event.key === 'Enter' || event.key === ' ') {
                                event.preventDefault()
                                toggleSelection()
                              }
                            } : undefined}
                            className={cn(
                              'group/sim-row grid w-full cursor-pointer items-center gap-1.5 rounded-md px-2 py-2 text-left transition-[background-color,color] duration-150 ease-[cubic-bezier(0.22,1,0.36,1)] motion-reduce:transition-none',
                              ROW_GRID,
                              'focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-inset focus-visible:ring-(--focus-ring)',
                              isRowRunning
                                ? 'bg-(--success-surface)'
                                : isSelected && 'bg-(--interactive-selected-bg)',
                            )}
                          >
                            <span
                              className={cn(
                                'mx-auto flex size-3.5 items-center justify-center rounded-full border transition-[background-color,border-color] duration-150',
                                !row && 'invisible',
                                isSelected
                                  ? 'border-(--interactive-primary-bg) bg-(--interactive-primary-bg)'
                                  : 'border-(--border-strong) bg-(--surface-bg)',
                              )}
                            >
                              <span
                                className={cn(
                                  'size-1.5 rounded-full bg-(--interactive-primary-text) transition-[transform,opacity] duration-150 ease-[cubic-bezier(0.22,1,0.36,1)] motion-reduce:transition-none',
                                  isSelected ? 'scale-100 opacity-100' : 'scale-50 opacity-0',
                                )}
                              />
                            </span>
                            <div className="min-w-0">
                              <Text as="div" size="xs" weight="semibold" truncate className="text-(--text-default)">
                                {description}
                              </Text>
                              {row ? (
                                <Text as="div" size="xs" mono tone="muted" className="mt-0.5 text-[11px]" truncate>
                                  {view.kind === 'community'
                                    ? `Year ${row.year}`
                                    : `PV ${row.pvFactor} · BESS ${row.batteryCapacity} kWh · ${row.powerContract} kW`}
                                </Text>
                              ) : (
                                <Text as="div" size="xs" tone="muted" className="mt-0.5 text-[11px]">
                                  Deleted; saved run kept
                                </Text>
                              )}
                            </div>
                            <div className="flex min-w-0 items-center gap-1.5">
                              {view.kind === 'community' ? (
                                <Network className="size-3.5 shrink-0 text-(--text-muted)" aria-hidden="true" />
                              ) : view.kind === 'building' ? (
                                <Building2 className="size-3.5 shrink-0 text-(--text-muted)" aria-hidden="true" />
                              ) : null}
                              <div className="min-w-0">
                                <Text as="span" size="xs" weight="medium" truncate className="block text-(--text-default)">
                                  {view.name}
                                </Text>
                                {view.problem ? (
                                  <Text as="span" size="xs" className="block text-[11px] text-(--warning-foreground)" truncate>
                                    {view.problem}
                                  </Text>
                                ) : (
                                  <Text as="span" size="xs" tone="muted" className="block text-[11px]" truncate>
                                    {view.kind === 'community'
                                      ? view.scope
                                        ? `Community · ${view.scope.buildingIds.length} building${view.scope.buildingIds.length === 1 ? '' : 's'}`
                                        : 'Community'
                                      : view.kind === 'building'
                                        ? 'Building'
                                        : '—'}
                                  </Text>
                                )}
                              </div>
                            </div>
                            <Text as="span" size="xs" mono weight="medium" className="justify-self-end text-right tabular-nums text-(--text-default)">
                              {formatPercent(run?.kpis?.SC)}
                            </Text>
                            <Text as="span" size="xs" mono weight="medium" className="justify-self-end text-right tabular-nums text-(--text-default)">
                              {formatPercent(run?.kpis?.SS)}
                            </Text>
                            <Text as="span" size="xs" mono weight="medium" className="justify-self-end text-right tabular-nums text-(--text-default)">
                              {formatNumber(run?.kpis?.Cost)}
                            </Text>
                            <div title={run?.runError ?? undefined} className="flex flex-col items-start gap-0.5">
                              <Badge status={run ? run.latestStatus : isRowRunning ? 'Running' : 'Draft'} size="xs" />
                              {run?.batteryResetDaily ? (
                                <Text as="span" size="xs" className="block text-[11px] leading-none text-(--warning-foreground)" title={BATTERY_RESET_EXPLANATION}>
                                  Battery reset
                                </Text>
                              ) : null}
                            </div>
                            <Text as="span" size="xs" mono tone="soft" truncate>
                              {run?.algorithm ?? '—'}
                            </Text>
                            <div className="min-w-0">
                              <Text as="span" size="xs" mono tone="soft" className="block truncate tabular-nums">
                                {run ? formatRunTime(run.completedAt ?? run.createdAt) : 'No run yet'}
                              </Text>
                              {run ? (
                                <Text as="span" size="xs" mono tone="muted" className="block text-[11px]">
                                  R-{run.runId}
                                </Text>
                              ) : null}
                            </div>
                            <div className="flex items-center justify-end gap-1">
                              {run?.comparable ? (
                                <Checkbox
                                  checked={selectedCompareRunIds.includes(run.runId)}
                                  onCheckedChange={() => toggleCompareRun(run.runId)}
                                  onClick={(event) => event.stopPropagation()}
                                  aria-label={`Compare run ${run.runId}`}
                                />
                              ) : (
                                <span aria-hidden="true" className="size-4 shrink-0" />
                              )}
                              {row ? (
                                <Button
                                  type="button"
                                  variant="ghost"
                                  size="icon-sm"
                                  className={cn(
                                    'size-6 shrink-0 rounded-[6px] text-(--text-muted) transition-[opacity,color,background-color] duration-150 hover:text-(--text-default) motion-reduce:transition-none [&_svg]:size-3.5',
                                    isSelected
                                      ? 'pointer-events-auto opacity-100'
                                      : 'pointer-events-none opacity-0 group-hover/sim-row:pointer-events-auto group-hover/sim-row:opacity-100 group-focus-within/sim-row:pointer-events-auto group-focus-within/sim-row:opacity-100 [@media(hover:none)]:pointer-events-auto [@media(hover:none)]:opacity-100',
                                  )}
                                  onClick={(event) => {
                                    event.stopPropagation()
                                    openEditModal(row)
                                  }}
                                  aria-label={`Edit experiment ${label}`}
                                  title="Edit experiment"
                                >
                                  <Pencil aria-hidden="true" />
                                </Button>
                              ) : (
                                <span aria-hidden="true" className="size-6 shrink-0" />
                              )}
                              <Button
                                type="button"
                                variant="ghost"
                                size="icon-sm"
                                className="size-6 shrink-0 rounded-[6px] text-(--text-muted) hover:text-(--text-default) [&_svg]:size-3.5"
                                onClick={(event) => {
                                  event.stopPropagation()
                                  toggleExpansion(entry.key)
                                }}
                                aria-expanded={isExpanded}
                                aria-label={`Toggle details for ${label}`}
                              >
                                <ChevronRight
                                  className={cn(
                                    'transition-transform duration-200 ease-[cubic-bezier(0.22,1,0.36,1)] motion-reduce:transition-none',
                                    isExpanded && 'rotate-90 text-(--accent-text)',
                                  )}
                                  aria-hidden="true"
                                />
                              </Button>
                            </div>
                          </div>
                          <Collapse open={isExpanded} lazy innerClassName="pt-1.5">
                            <div className="px-2">
                              {run?.runError ? (
                                <Alert variant="danger" size="compact" className="mb-2.5" description={`Run ${run.runId} failed: ${run.runError}`} />
                              ) : null}
                              {run?.batteryResetDaily ? (
                                <Alert variant="warning" size="compact" className="mb-2.5" description={BATTERY_RESET_EXPLANATION} />
                              ) : null}
                              {row ? renderConfiguration(row, view.kind === 'community') : null}
                            </div>
                          </Collapse>
                        </div>
                      )
                    })}
                  </div>
                </div>
              </div>
            </div>
          )}
        </div>
      </div>
      <DashboardCreateScenarioModal
        open={showCreateModal}
        editing={editingRowId !== null}
        onClose={() => { setShowCreateModal(false); setEditingRowId(null) }}
        onCreate={handleCreateSimulation}
        target={
          targets.length > 0
            ? {
                value: createTargetKey,
                options: targets.map((option) => ({ value: scopeKey(option), label: scopeLabel(option) })),
                locked: editingLocked,
                community: createTarget?.kind === 'community',
                demand: createTargetDemand,
                onChange: setCreateTargetKey,
              }
            : undefined
        }
        initialDraft={
          editingRow
            ? ({
                description: String(editingRow.description ?? ''),
                year: String(editingRow.year ?? '2021'),
                isThermal: String(editingRow.isThermal) === '1' ? 'Yes' : 'No',
                retrofitPackage: String(editingRow.retrofitPackage ?? 'Basecase'),
                retrofitParameters: String(editingRow.retrofitParameters ?? ''),
                pvFactor: String(editingRow.pvFactor ?? '0'),
                batteryCapacity: String(editingRow.batteryCapacity ?? '0'),
                batteryScale: String(editingRow.batteryScale ?? '0'),
                batteryCycle: String(editingRow.batteryCycle ?? '1'),
                batteryUse: String(editingRow.batteryUse ?? '0'),
                batteryRate: String(editingRow.batteryRate ?? '0'),
                socMin: String(editingRow.socMin ?? '0'),
                socMax: String(editingRow.socMax ?? '0'),
                socLast: String(editingRow.socLast ?? '0'),
                powerContract: String(editingRow.powerContract ?? '0'),
                chargeEff: String(editingRow.chargeEff ?? '0'),
                dischargeEff: String(editingRow.dischargeEff ?? '0'),
                status: String(editingRow.status ?? 'pending'),
              } satisfies SimulationDraft)
            : initialDraft
        }
      />
      <DashboardRunSimulationModal
        open={showRunModal}
        selectedCount={selectedRowIds.length}
        config={effectiveRunConfig}
        scope={selection.scope ?? undefined}
        progress={runProgress}
        onChange={setRunConfig}
        onClose={() => setShowRunModal(false)}
        onRun={() => void handleRunSelected()}
        onStop={stopRunning}
        isRunning={isRunning}
      />
    </>
  );
}
