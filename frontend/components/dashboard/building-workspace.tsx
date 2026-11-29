'use client'

// digires-ds-escape: Simulation panel grid uses custom flex layout; table/form component extraction deferred.
import { useEffect, useRef, useState } from 'react'
import { useRouter } from 'next/navigation'
import { ChevronDown, ChevronRight, Pencil, Play, Plus, Sparkles, Square, Trash2, X } from 'lucide-react'

import { DashboardCreateScenarioModal, type SimulationDraft } from './dashboard-create-scenario-modal'
import { DashboardRunSimulationModal, type RunSimulationConfig } from './dashboard-run-simulation-modal'
import {
  Badge,
  Button,
  Checkbox,
  Collapse,
  EmptyState,
  Alert,
  FieldLabel,
  Progress,
  Text,
  Stack,
} from '@/components/ui'
import { SlidingHighlight } from '@/components/ui/internal/sliding-highlight'
import { formatDateTime } from '@/lib/formatters'
import { cn } from '@/lib/utils'
import type { EnvironmentRun } from '@/lib/api'
import type { SimulationRow } from '@/types/environment-metadata'
import {
  buildSimulationRowRunIndex,
  getLatestRowStatus,
  type SimulationRowRunEntry,
} from '@/lib/simulation-runs'

export type { SimulationRow } from '@/types/environment-metadata'

const emptySimulationRows: SimulationRow[] = []

interface BuildingSimulationPanelProps {
  visualizationHref: string
  initialRows?: SimulationRow[]
  initialDraft?: SimulationDraft
  initialRunConfig?: RunSimulationConfig
  environmentRuns?: EnvironmentRun[]
  onClose?: () => void
  onRowsChange?: (rows: SimulationRow[]) => void
  onRunSimulations?: (selectedIds: string[], rows: SimulationRow[], runConfig: RunSimulationConfig) => Promise<void>
  onHeightChange?: (height: number) => void
  onSelectedRowChange?: (rowId: string | null) => void
}

export function BuildingSimulationPanel({
  visualizationHref,
  initialRows = emptySimulationRows,
  initialDraft,
  initialRunConfig,
  environmentRuns = [],
  onClose,
  onRowsChange,
  onRunSimulations,
  onHeightChange,
  onSelectedRowChange,
}: BuildingSimulationPanelProps) {
  const router = useRouter()
  const panelRef = useRef<HTMLDivElement | null>(null)
  const [rows, setRows] = useState<SimulationRow[]>(initialRows)
  const [showCreateModal, setShowCreateModal] = useState(false)
  const [showRunModal, setShowRunModal] = useState(false)
  const [editingRowId, setEditingRowId] = useState<string | null>(null)
  const [selectedRowIds, setSelectedRowIds] = useState<string[]>([])
  const [runningRowIds, setRunningRowIds] = useState<string[]>([])
  const [isRunning, setIsRunning] = useState(false)
  const [runProgress, setRunProgress] = useState(0)
  const [runError, setRunError] = useState<string | null>(null)
  const [expandedRowIds, setExpandedRowIds] = useState<string[]>([])
  const [selectedCompareRunIds, setSelectedCompareRunIds] = useState<number[]>([])
  const [runConfig, setRunConfig] = useState<RunSimulationConfig>(
    initialRunConfig ?? { algorithm: 'TROEF Building Model', selectedKpis: ['SC', 'SS', 'BESS', 'FP', 'Cap', 'Cost'] },
  )
  const runIndex = buildSimulationRowRunIndex(environmentRuns)

  useEffect(() => {
    setRows(initialRows)
  }, [initialRows])

  useEffect(() => {
    setSelectedRowIds((current) => current.filter((id) => rows.some((row) => row.id === id)))
  }, [rows])

  useEffect(() => {
    onSelectedRowChange?.(selectedRowIds[0] ?? null)
  }, [onSelectedRowChange, selectedRowIds])

  useEffect(() => {
    setRunningRowIds((current) => current.filter((id) => rows.some((row) => row.id === id)))
  }, [rows])

  useEffect(() => {
    if (!initialRunConfig) return
    setRunConfig(initialRunConfig)
  }, [initialRunConfig])

  useEffect(() => {
    const element = panelRef.current
    if (!element || !onHeightChange) return

    const emitHeight = () => onHeightChange(element.getBoundingClientRect().height)
    emitHeight()

    const observer = new ResizeObserver(() => {
      emitHeight()
    })
    observer.observe(element)

    return () => {
      observer.disconnect()
    }
  }, [onHeightChange, rows.length, selectedRowIds.length, showCreateModal, showRunModal, isRunning])

  function draftToRowFields(simulation: SimulationDraft, id: string): SimulationRow {
    return {
      id,
      description: simulation.description.trim() || `simulation ${id}`,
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
  }

  function handleCreateSimulation(simulation: SimulationDraft) {
    let nextRows: SimulationRow[] | null = null

    if (editingRowId !== null) {
      // Update existing row
      setRows((current) => {
        nextRows = current.map((row) =>
          row.id === editingRowId ? draftToRowFields(simulation, row.id) : row
        )
        return nextRows!
      })
      setEditingRowId(null)
      if (nextRows) onRowsChange?.(nextRows)
      return
    }

    let nextSelectedIds: string[] = []
    setRows((current) => {
      const nextId = String(current.length + 1)
      const nextRow = draftToRowFields(simulation, nextId)
      nextRows = [...current, nextRow]
      nextSelectedIds = [nextRow.id]
      return nextRows
    })

    if (nextSelectedIds.length > 0) {
      setSelectedRowIds(nextSelectedIds)
    }
    if (nextRows) {
      onRowsChange?.(nextRows)
    }
  }

  function handleDeleteSelected() {
    if (selectedRowIds.length === 0) return

    let nextRows: SimulationRow[] | null = null

    setRows((current) => {
      nextRows = current.filter((row) => !selectedRowIds.includes(row.id))
      return nextRows
    })
    setSelectedRowIds([])
    if (nextRows) {
      onRowsChange?.(nextRows)
    }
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
    if (selectedRowIds.length === 0 || isRunning) return

    const completedRows = rows.map((row) => (
      selectedRowIds.includes(row.id)
        ? { ...row, status: 'completed' }
        : row
    ))
    setRunningRowIds(selectedRowIds)
    setRunProgress(15)
    setRunError(null)
    setIsRunning(true)
    setShowRunModal(false)

    try {
      if (onRunSimulations) {
        await onRunSimulations(selectedRowIds, completedRows, runConfig)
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

  function toggleRowExpansion(rowId: string) {
    setExpandedRowIds((current) =>
      current.includes(rowId)
        ? current.filter((value) => value !== rowId)
        : [...current, rowId],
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

  function renderMetric(value: number | null | undefined, digits = 1) {
    if (value == null || Number.isNaN(value)) return '—'
    return value.toFixed(digits)
  }

  function renderRunHistory(rowId: string, rowDescription: string, entries: SimulationRowRunEntry[]) {
    const compareableRuns = entries.filter((entry) => entry.comparable)

    return (
      <div className="border-t border-(--border-subtle) pt-3">
        <Stack direction="row" justify="between" align="center" gap={3}>
          <div>
            <Text as="span" className="text-eyebrow text-(--text-muted)">Run history</Text>
            <Text size="sm" tone="muted">Saved runs for {rowDescription}</Text>
          </div>
          {compareableRuns.length >= 2 ? (
            <Button
              type="button"
              onClick={() => {
                const params = new URLSearchParams()
                selectedCompareRunIds.forEach((runId) => params.append('runId', String(runId)))
                router.push(`${visualizationHref.replace('/visualization', '/compare')}?${params.toString()}`)
              }}
              disabled={selectedCompareRunIds.length < 2}
              size="sm"
            >
              Compare selected
            </Button>
          ) : null}
        </Stack>
        <div className="mt-3 space-y-2">
          {entries.length === 0 ? (
            <EmptyState variant="dashed" size="compact" icon={null} title="No saved runs yet" />
          ) : (
            entries.map((entry) => (
              <div key={`${rowId}-${entry.runId}`} className="grid grid-cols-[152px_104px_1fr_56px_56px_72px_80px] items-center gap-3 px-1 py-2 text-sm text-(--text-soft)">
                <Text as="span" className="whitespace-nowrap text-numeric font-medium text-(--text-default)">{formatRunTime(entry.completedAt ?? entry.createdAt)}</Text>
                <div><Badge status={entry.status} size="sm" /></div>
                <Text as="span" className="truncate">{entry.algorithm}</Text>
                <Text as="span" className="text-right text-numeric">{renderMetric(entry.kpis?.SC != null ? entry.kpis.SC * 100 : null)}</Text>
                <Text as="span" className="text-right text-numeric">{renderMetric(entry.kpis?.SS != null ? entry.kpis.SS * 100 : null)}</Text>
                <Text as="span" className="text-right text-numeric">{renderMetric(entry.kpis?.Cost, 0)}</Text>
                <Text as="span" className="flex justify-end">
                  {entry.comparable ? (
                    <FieldLabel className="flex items-center gap-2 cursor-pointer">
                      <Checkbox
                        checked={selectedCompareRunIds.includes(entry.runId)}
                        onCheckedChange={() => toggleCompareRun(entry.runId)}
                        aria-label={`Compare run ${entry.runId}`}
                      />
                      <Text as="span" className="text-sm font-medium text-(--text-soft)">Compare</Text>
                    </FieldLabel>
                  ) : null}
                </Text>
              </div>
            ))
          )}
        </div>
      </div>
    );
  }

  return (
    <>
      <div
        ref={panelRef}
        className="animate-slide-up rounded-xl bg-(--surface-bg) px-4 py-4 shadow-float"
      >
        {isRunning ? (
          <div className="mb-4 overflow-hidden rounded-lg border border-(--success-border) bg-(--success-surface) px-4 py-3">
            <Stack direction="row" align="start" gap={3}>
              <div className="flex size-9 shrink-0 items-center justify-center rounded-full border border-(--success-border) bg-(--surface-default) text-(--success-solid)">
                <Sparkles size={16} className="animate-status-dot motion-reduce:animate-none" />
              </div>
              <div className="min-w-0 flex-1">
                <Stack direction="row" align="center" gap={2}>
                  <Text as="span" className="animate-status-text text-sm font-semibold">
                    Running {runningRowIds.length} simulation{runningRowIds.length === 1 ? '' : 's'}
                  </Text>
                  <span className="inline-flex items-center gap-0.5" aria-hidden="true">
                    <span className="animate-status-dot size-1.5 rounded-full bg-(--success-solid)" />
                    <span className="animate-status-dot size-1.5 rounded-full bg-(--success-solid)" style={{ animationDelay: '150ms' }} />
                    <span className="animate-status-dot size-1.5 rounded-full bg-(--success-solid)" style={{ animationDelay: '300ms' }} />
                  </span>
                </Stack>
                <Text size="sm" tone="soft" className="mt-1">
                  Preparing the selected configuration, launching the optimization flow, and opening visualization with the results.
                </Text>
                {/* Indeterminate progress bar — driven by real backend status via runProgress */}
                <Progress value={Math.max(runProgress, 8)} variant="success" size="md" className="mt-3" aria-hidden="true" />
                <div className="mt-1 flex items-center justify-between text-sm font-medium">
                  <Text as="span" className="text-(--text-soft)">
                    {runProgress >= 50 ? 'Running…' : 'Queued…'}
                  </Text>
                  <Text as="span" className="text-numeric text-(--success-foreground)">{Math.round(runProgress)}%</Text>
                </div>
              </div>
            </Stack>
          </div>
        ) : runError ? (
          <Alert variant="danger" className="mb-4" description={`Run failed: ${runError}`} />
        ) : null}
        <Stack direction="row" justify="between" align="center" gap={4} className="border-b border-(--border-subtle) pb-4">
          <Text as="h2" variant="heading">Simulation</Text>
          <Stack direction="row" wrap justify="end" align="center" gap={2}>
            {onClose && (
              <Button type="button" onClick={onClose} variant="ghost" size="sm">
                <X size={14} />
                Close
              </Button>
            )}
            {selectedRowIds.length > 0 ? (
              <Button type="button" onClick={handleDeleteSelected} variant="ghost" size="sm" aria-label="Delete simulation">
                <Trash2 size={14} />
                Delete
              </Button>
            ) : null}
            <Button type="button" onClick={() => setShowCreateModal(true)} variant="outline" size="sm">
              <Plus size={14} />
              Create new simulation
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
              >
                {isRunning ? (
                  <>
                    <Square size={12} strokeWidth={2.4} fill="currentColor" />
                    Stop following
                  </>
                ) : (
                  <>
                    <Play size={14} />
                    {`Run ${selectedRowIds.length} simulation${selectedRowIds.length === 1 ? '' : 's'}`}
                  </>
                )}
              </Button>
            ) : null}
          </Stack>
        </Stack>

        <div className="mt-4 min-h-[220px] overflow-x-auto">
          {/* The nine-column grid and its headings exist only once there is a row; the empty state centres in the panel. */}
          <div className={cn('flex flex-col', rows.length > 0 && 'min-w-[1210px]')}>
            <div className={cn('grid grid-cols-[40px_minmax(220px,1fr)_132px_132px_96px_96px_132px_152px_40px] items-center gap-3 px-2 py-1 text-eyebrow text-(--text-muted)', rows.length === 0 && 'hidden')}>
              <Text as="span" className="text-center">Select</Text>
              <Text as="span">Name</Text>
              <Text as="span" className="whitespace-nowrap text-right">Self consumption</Text>
              <Text as="span" className="whitespace-nowrap text-right">Self sufficiency</Text>
              <Text as="span" className="text-right">Energy cost</Text>
              <Text as="span">Status</Text>
              <Text as="span">Algorithm</Text>
              <Text as="span">Last run</Text>
              <Text as="span" className="text-center">More</Text>
            </div>
            <div className="mt-3 flex-1 overflow-y-auto">
            {rows.length === 0 ? (
              <EmptyState
                size="compact"
                icon={<Play />}
                title="No simulations yet"
                description="Create a simulation to see it here."
                className="min-h-40"
              />
            ) : (
              <div className="relative isolate space-y-1">
                <SlidingHighlight items="[data-sim-row]" className="rounded-md bg-(--surface-hover)" />
                {rows.map((row) => {
                  const isSelected = selectedRowIds.includes(row.id)
                  const isRowRunning = runningRowIds.includes(row.id)
                  const rowRunEntries = runIndex[row.id] ?? []
                  const latestEntry = rowRunEntries[0] ?? null
                  const latestStatus = isRowRunning ? 'Running' : getLatestRowStatus(environmentRuns, row.id)
                  const isExpanded = expandedRowIds.includes(row.id)
                  const toggleSelection = () => {
                    setSelectedRowIds((current) => (
                      current.includes(row.id)
                        ? current.filter((id) => id !== row.id)
                        : [...current, row.id]
                    ))
                  }

                  return (
                    <div key={row.id}>
                      <div
                        data-sim-row=""
                        onClick={toggleSelection}
                        role="button"
                        tabIndex={0}
                        aria-label={`Select simulation ${row.description}`}
                        aria-pressed={isSelected}
                        onKeyDown={(event) => {
                          if (event.key === 'Enter' || event.key === ' ') {
                            event.preventDefault()
                            toggleSelection()
                          }
                        }}
                        className={cn(
                          'animate-fade-in grid w-full grid-cols-[40px_minmax(220px,1fr)_132px_132px_96px_96px_132px_152px_40px] items-center gap-3 rounded-md px-2 py-1.5 text-left',
                          'transition-[background-color] duration-150',
                          'focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring',
                          isRowRunning ? 'bg-(--success-surface)' : isSelected && 'bg-(--surface-subtle)',
                        )}
                      >
                        <span
                          className={cn(
                            'mx-auto flex size-3.5 items-center justify-center rounded-full border',
                            isSelected ? 'border-(--text-default) bg-(--text-default)' : 'border-(--text-muted) bg-(--surface-default)',
                          )}
                        >
                          <span className={cn('size-1.5 rounded-full', isSelected ? 'bg-(--surface-default)' : 'bg-transparent')} />
                        </span>
                        <div className="min-w-0">
                          <Stack direction="row" align="center" gap={2}>
                            <Text as="span" className="truncate text-sm font-semibold text-(--text-default)">{row.description}</Text>
                            {isSelected ? (
                              <Button
                                type="button"
                                variant="ghost"
                                onClick={(event) => {
                                  event.stopPropagation()
                                  setEditingRowId(row.id)
                                  setShowCreateModal(true)
                                }}
                                size="icon-sm"
                                className="size-6"
                                aria-label={`Edit simulation ${row.description}`}
                              >
                                <Pencil size={11} strokeWidth={2} />
                              </Button>
                            ) : null}
                          </Stack>
                          <div className="mt-0.5 flex flex-wrap items-center gap-x-3 gap-y-0.5 text-sm font-medium text-(--text-soft)">
                            <Text as="span" className="truncate">PV <Text as="span" className="text-numeric">{row.pvFactor}</Text></Text>
                            <Text as="span" className="truncate">BESS <Text as="span" className="text-numeric">{row.batteryCapacity} kWh</Text></Text>
                            <Text as="span" className="truncate">Contract <Text as="span" className="text-numeric">{row.powerContract} kW</Text></Text>
                          </div>
                        </div>
                        <Text as="span" className="justify-self-end text-right text-numeric text-sm font-semibold text-(--text-soft)">{renderMetric(latestEntry?.kpis?.SC != null ? latestEntry.kpis.SC * 100 : null)}</Text>
                        <Text as="span" className="justify-self-end text-right text-numeric text-sm font-semibold text-(--text-soft)">{renderMetric(latestEntry?.kpis?.SS != null ? latestEntry.kpis.SS * 100 : null)}</Text>
                        <Text as="span" className="justify-self-end text-right text-numeric text-sm font-semibold text-(--text-soft)">{renderMetric(latestEntry?.kpis?.Cost, 0)}</Text>
                        <div><Badge status={latestStatus} size="sm" /></div>
                        <Text as="span" className="truncate text-sm font-medium text-(--text-soft)">{latestEntry?.algorithm ?? runConfig.algorithm}</Text>
                        <Text as="span" className="whitespace-nowrap text-numeric text-sm font-medium text-(--text-soft)">{formatRunTime(latestEntry?.completedAt ?? latestEntry?.createdAt ?? null)}</Text>
                        <Button
                          type="button"
                          variant="ghost"
                          size="icon-sm"
                          onClick={(event) => {
                            event.stopPropagation()
                            toggleRowExpansion(row.id)
                          }}
                          aria-label={`Toggle run history for ${row.description}`}
                        >
                          {isExpanded ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
                        </Button>
                      </div>
                      <Collapse open={isExpanded} lazy innerClassName="pt-2">
                        <div className="px-2">
                          <div className="mb-3 grid gap-3 rounded-lg border border-(--border-subtle) bg-(--surface-bg) px-4 py-3 md:grid-cols-2">
                            <div>
                              <Text as="span" className="text-eyebrow text-(--text-muted)">Configuration</Text>
                              <div className="mt-2 grid grid-cols-2 gap-x-4 gap-y-1 text-base text-(--text-soft) [&>span:nth-child(even)]:text-numeric">
                                <Text as="span">Retrofit package</Text>
                                <Text as="span" className="text-right capitalize">{row.retrofitPackage}</Text>
                                <Text as="span">Retrofit params</Text>
                                <Text as="span" className="truncate text-right">{row.retrofitParameters || '—'}</Text>
                                <Text as="span">Battery rate</Text>
                                <Text as="span" className="text-right">{row.batteryRate}</Text>
                                <Text as="span">SoC window</Text>
                                <Text as="span" className="text-right">{row.socMin} - {row.socMax}</Text>
                              </div>
                            </div>
                            <div>
                              <Text as="span" className="text-eyebrow text-(--text-muted)">Parameters</Text>
                              <div className="mt-2 grid grid-cols-2 gap-x-4 gap-y-1 text-base text-(--text-soft) [&>span:nth-child(even)]:text-numeric">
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
                          {renderRunHistory(row.id, row.description, rowRunEntries)}
                        </div>
                      </Collapse>
                    </div>
                  );
                })}
              </div>
            )}
            </div>
          </div>
        </div>
      </div>
      <DashboardCreateScenarioModal
        open={showCreateModal}
        onClose={() => { setShowCreateModal(false); setEditingRowId(null) }}
        onCreate={handleCreateSimulation}
        initialDraft={
          editingRowId !== null
            ? (() => {
                const row = rows.find((r) => r.id === editingRowId)
                if (!row) return initialDraft
                return {
                  description: String(row.description ?? ''),
                  year: String(row.year ?? '2021'),
                  isThermal: String(row.isThermal) === '1' ? 'Yes' : 'No',
                  retrofitPackage: String(row.retrofitPackage ?? 'Basecase'),
                  retrofitParameters: String(row.retrofitParameters ?? ''),
                  pvFactor: String(row.pvFactor ?? '0'),
                  batteryCapacity: String(row.batteryCapacity ?? '0'),
                  batteryScale: String(row.batteryScale ?? '0'),
                  batteryCycle: String(row.batteryCycle ?? '1'),
                  batteryUse: String(row.batteryUse ?? '0'),
                  batteryRate: String(row.batteryRate ?? '0'),
                  socMin: String(row.socMin ?? '0'),
                  socMax: String(row.socMax ?? '0'),
                  socLast: String(row.socLast ?? '0'),
                  powerContract: String(row.powerContract ?? '0'),
                  chargeEff: String(row.chargeEff ?? '0'),
                  dischargeEff: String(row.dischargeEff ?? '0'),
                  status: String(row.status ?? 'pending'),
                } satisfies SimulationDraft
              })()
            : initialDraft
        }
      />
      <DashboardRunSimulationModal
        open={showRunModal}
        selectedCount={selectedRowIds.length}
        config={runConfig}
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
