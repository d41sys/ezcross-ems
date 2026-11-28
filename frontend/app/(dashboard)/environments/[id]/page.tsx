'use client'

import { startTransition, useCallback, useEffect, useMemo, useState, use } from 'react'
import { AnimatePresence, motion } from 'framer-motion'
import { useSession } from 'next-auth/react'
import { useRouter, useSearchParams } from 'next/navigation'
import { Building2 } from 'lucide-react'
import { getEnvironments, getLecs, type Asset, type Environment } from '@/lib/api'
import { EmptyState, useFilePicker, useToast } from '@/components/ui'
import { cn } from '@/lib/utils'
import {
  extractGridCanvasState,
  extractStoredBuildingInfo,
  extractStoredRunConfig,
  extractStoredSimulationRows,
  type GridCanvasState,
} from '@/lib/environment-metadata'
import { useEnvironmentEditorStore } from '@/stores/environment-editor-store'
import { LecDetailDialog } from '@/components/lec-panel/lec-detail-dialog'
import { BuildingDetailDialog } from '@/components/building-panel/building-detail-dialog'
import { useEnvironmentRun } from '@/hooks/use-environment-run'
import { EnvLoadingBar } from '@/components/layout/env-loading-bar'
import { buildSimulationDraftDefaults, buildSystemConfig, createDefaultNodeState } from '@/lib/environment-editor-config'
import {
  EnergySystemFlow,
  type PlannerLiveSnapshot,
  type SystemConfig,
} from '@/components/energy-system/energy-system-flow'
import { EnvironmentEditorToolbar } from '@/components/energy-system/environment-editor-toolbar'
import { EnvironmentTabs } from '@/components/layout/environment-tabs'
import { CanvasViewToggle, type CanvasView } from '@/components/energy-system/canvas-view-toggle'
import { IsometricSiteView } from '@/components/energy-system/isometric-site-view'
import { BuildingInspector, SiteSummaryCard } from '@/components/energy-system/site-panels'
import { useCommandPalette } from '@/components/command-palette'
import { NetworkTreeView } from '@/components/energy-system/network-tree-view'
import { CreateLecDialog } from '@/components/energy-system/create-lec-dialog'
import { calculateDistance, formatDistance } from '@/lib/spatial-utils'
import { generateSuggestions, type Suggestion } from '@/lib/spatial-suggestions'
import { connectInChain, arrangeInGrid, distributeEvenly } from '@/lib/bulk-operations'
import { SuggestionPanel } from '@/components/energy-system/suggestion-panel'
import { MultiSelectToolbar, type BulkAction } from '@/components/energy-system/multi-select-toolbar'
import { EditorDock } from '@/components/energy-system/editor-dock'
import { DragPalette } from '@/components/energy-system/drag-palette'
import { SaveTemplateDialog } from '@/components/energy-system/save-template-dialog'
import { EditTemplateDialog } from '@/components/energy-system/edit-template-dialog'
import { RenameEnvironmentDialog } from '@/components/energy-system/rename-environment-dialog'
import { FloatingCanvasToolbar } from '@/components/energy-system/floating-canvas-toolbar'
import { NodeContextMenu, type NearbyNode } from '@/components/energy-system/node-context-menu'
import { PropertiesPanel } from '@/components/energy-system/properties-panel'
import type { EnergyNodeKind } from '@/components/energy-system/types'
import { BuildingSimulationPanel } from '@/components/dashboard/building-workspace'
import { useHeaderState } from '@/components/layout/header-state'
import { getLatestCompletedRunForRow } from '@/lib/simulation-runs'
import { useEnvironmentData } from './hooks/use-environment-data'
import { useCanvasHistory } from './hooks/use-canvas-history'
import { useEnvironmentAutosave } from './hooks/use-environment-autosave'
import { useEditorKeyboardShortcuts } from './hooks/use-editor-keyboard-shortcuts'
import { useGridCanvas } from './hooks/use-grid-canvas'
import { useEnvironmentMutations } from './hooks/use-environment-mutations'
import { useSpatialTemplates } from './hooks/use-spatial-templates'
import { useSimulationRun } from './hooks/use-simulation-run'

interface NodeMenuState {
  nodeId: string
  x: number
  y: number
}

const LEGACY_CONFIG_NODE_IDS = ['grid', 'bess', 'pv', 'heatPump', 'boiler', 'elecDemand', 'heatDemand']

const KIND_MAP: Record<string, EnergyNodeKind> = {
  grid: 'gridNode',
  bess: 'bessNode',
  pv: 'pvNode',
  heatPump: 'heatPumpNode',
  boiler: 'boilerNode',
  elecDemand: 'electricityDemandNode',
  heatDemand: 'heatDemandNode',
}

const DEFAULT_LABEL_MAP: Record<string, string> = {
  grid: 'Electricity Grid',
  bess: 'Battery (BESS)',
  pv: 'Photovoltaic',
  heatPump: 'Heat Pump',
  boiler: 'Gas Boiler',
  elecDemand: 'Electricity Demand',
  heatDemand: 'Heat Demand',
}

export default function EnvironmentPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params)
  const envId = Number(id)

  const { data: session, status } = useSession()
  const router = useRouter()
  const searchParams = useSearchParams()
  const returnTo = searchParams.get('returnTo')
  const token = session?.user?.accessToken ?? ''
  const { toast } = useToast()
  const { setHeaderState, clearHeaderState } = useHeaderState()
  const { selectedLecId, setSelectedLecId, closeAll } = useEnvironmentEditorStore()

  // ── Local UI state ────────────────────────────────────────────────────────
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null)
  const [selectedNodeIds, setSelectedNodeIds] = useState<string[]>([])
  const [activeLecId, setActiveLecId] = useState<number | null>(null)
  const [hoveredLecId, setHoveredLecId] = useState<number | null>(null)
  const [selectedBuildingId, setSelectedBuildingId] = useState<number | null>(null)
  const [selectedSimulationRowId, setSelectedSimulationRowId] = useState<string | null>(null)
  const [showSimulationPanel, setShowSimulationPanel] = useState(false)
  const [chosenView, setView] = useState<CanvasView | null>(null)
  const [environments, setEnvironments] = useState<Environment[]>([])
  const { openCommandPalette } = useCommandPalette()
  const [showCreateLecDialog, setShowCreateLecDialog] = useState(false)
  const [nodeMenu, setNodeMenu] = useState<NodeMenuState | null>(null)
  const [simulationPanelHeight, setSimulationPanelHeight] = useState(0)
  const [panelCloseSignal, setPanelCloseSignal] = useState(0)


  const closeAllPanels = useCallback(() => {
    setPanelCloseSignal((p) => p + 1)
    closeAll()
  }, [closeAll])

  const onError = useCallback((message: string) => toast('error', message), [toast])
  const closeNodeMenu = useCallback(() => setNodeMenu(null), [])

  // ── Canvas config + undo/redo ─────────────────────────────────────────────
  const history = useCanvasHistory(null)
  const { config, setConfig, commitConfigUpdate, handleUndo, handleRedo, canUndo, canRedo, resetHistory } = history

  // ── Data loading + entity state ───────────────────────────────────────────
  const data = useEnvironmentData({
    token,
    envId,
    status,
    onLoaded: (nextConfig) => {
      resetHistory(nextConfig)
      setSelectedNodeId(null)
      setSelectedBuildingId(null)
    },
    onLoadError: () => router.push('/dashboard'),
    onUnauthenticated: () => router.push('/auth/login'),
  })
  const {
    env, setEnv,
    buildings, setBuildings,
    assets, setAssets,
    lecs, setLecs,
    environmentRuns, setEnvironmentRuns,
    gridCanvasState, setGridCanvasState,
    simulationRows, setSimulationRows,
    buildingInfo, setBuildingInfo,
    runConfig, setRunConfig,
    loading, minDone,
  } = data
  // Decided once per load: an empty site opens on the diagram, where the first building is added,
  // and stays there while buildings are dropped in.
  if (chosenView === null && !loading) setView(buildings.length > 0 ? 'isometric' : 'diagram')
  const view: CanvasView = chosenView ?? 'diagram'
  const showNetworkView = view === 'network'

  // Wizard Step 4 deep-link: /environments/:id?buildingId=N opens that
  // building's dialog once data has loaded, then clears the param.
  useEffect(() => {
    const buildingIdParam = searchParams.get('buildingId')
    if (!buildingIdParam || loading || !minDone) return
    const buildingId = Number(buildingIdParam)
    if (!Number.isFinite(buildingId) || !buildings.some((building) => building.id === buildingId)) return
    startTransition(() => {
      setSelectedBuildingId(buildingId)
      setSelectedNodeId(`building-${buildingId}`)
    })
    const next = new URLSearchParams(searchParams.toString())
    next.delete('buildingId')
    router.replace(`?${next.toString()}`, { scroll: false })
  }, [searchParams, loading, minDone, buildings, router])

  const commitGridCanvasUpdate = useCallback(
    (updater: (prev: GridCanvasState) => GridCanvasState) => {
      setGridCanvasState((prev) => {
        if (!prev) return prev
        const next = updater(prev)
        return JSON.stringify(next) === JSON.stringify(prev) ? prev : next
      })
    },
    [setGridCanvasState],
  )

  const { startPolling: startRunPolling } = useEnvironmentRun(token || null, env?.id ?? null, null)

  // ── Autosave ──────────────────────────────────────────────────────────────
  useEnvironmentAutosave({
    token,
    env,
    config,
    gridCanvasState,
    simulationRows,
    buildingInfo,
    runConfig,
    onSaved: setEnv,
    onUnauthorized: () => router.push('/auth/login'),
  })

  // ── Header ────────────────────────────────────────────────────────────────
  useEffect(() => {
    if (!env) return
    setHeaderState({ title: env.name, meta: env.status })
    return () => clearHeaderState()
  }, [clearHeaderState, env, setHeaderState])

  // ── Grid canvas mutations ─────────────────────────────────────────────────
  const grid = useGridCanvas({
    token,
    env,
    buildings,
    gridCanvasState,
    commitGridCanvasUpdate,
    setBuildings,
    setSelectedNodeId,
    closeNodeMenu,
    onError,
  })

  // ── Backend mutations (delete/upload/status/rename/import/export) ──────────
  const mutations = useEnvironmentMutations({
    token,
    env,
    config,
    gridCanvasState,
    buildingInfo,
    runConfig,
    simulationRows,
    selectedLecId,
    setEnv,
    setConfig,
    setBuildings,
    setLecs,
    setBuildingInfo,
    setSelectedLecId,
    commitConfigUpdate,
    commitGridCanvasUpdate,
    onError,
    onUnauthorized: () => router.push('/auth/login'),
    onDeleted: () => router.push('/dashboard'),
  })

  const handleDeleteNode = useCallback(
    async (nodeId: string) => {
      await mutations.handleDeleteNode(nodeId)
      setSelectedNodeId(null)
      setNodeMenu(null)
    },
    [mutations],
  )

  // ── Templates ─────────────────────────────────────────────────────────────
  const templates = useSpatialTemplates({
    token,
    env,
    buildings,
    assets,
    gridCanvasState,
    setEnv,
    setBuildings,
    commitGridCanvasUpdate,
  })

  // ── Simulation run ────────────────────────────────────────────────────────
  const handleRunSimulations = useSimulationRun({
    token,
    env,
    config,
    gridCanvasState,
    buildingInfo,
    setEnv,
    setSimulationRows,
    setRunConfig,
    setEnvironmentRuns,
    startRunPolling,
  })

  // ── Keyboard shortcuts ────────────────────────────────────────────────────
  useEditorKeyboardShortcuts({
    selectedNodeId,
    onEscape: () => {
      setNodeMenu(null)
      setSelectedNodeId(null)
      setSelectedBuildingId(null)
    },
    onDelete: (id) => void handleDeleteNode(id),
    onUndo: handleUndo,
    onRedo: handleRedo,
  })

  // Node menu (FloatingMenu / Radix) self-dismisses via its onClose → setNodeMenu(null).

  // ── Selection handlers ────────────────────────────────────────────────────
  const handleNodeSelect = useCallback((nodeId: string) => {
    setNodeMenu(null)
    if (!nodeId) {
      setSelectedNodeId(null)
      return
    }
    if (nodeId.startsWith('lec-')) {
      setSelectedLecId(Number(nodeId.replace('lec-', '')))
      return
    }
    setPanelCloseSignal((p) => p + 1) // the dock panel and the inspector share one corner
    setSelectedNodeId((prev) => (prev === nodeId ? null : nodeId))
  }, [setSelectedLecId])

  const handleNodeContextMenu = useCallback((nodeId: string, position: { x: number; y: number }) => {
    setNodeMenu({ nodeId, x: position.x + 8, y: position.y + 8 })
  }, [])

  const handleToggle = useCallback((nodeId: string) => {
    commitConfigUpdate((prev) => {
      const old = prev.nodeStates[nodeId] ?? createDefaultNodeState()
      return { ...prev, nodeStates: { ...prev.nodeStates, [nodeId]: { ...old, enabled: !old.enabled } } }
    })
  }, [commitConfigUpdate])

  const handleChange = useCallback((nodeId: string, patch: Partial<SystemConfig['nodeStates'][string]>) => {
    commitConfigUpdate((prev) => {
      const old = prev.nodeStates[nodeId] ?? createDefaultNodeState()
      return { ...prev, nodeStates: { ...prev.nodeStates, [nodeId]: { ...old, ...patch } } }
    })
  }, [commitConfigUpdate])

  const handleOpenBuilding = useCallback((buildingId: number) => {
    setSelectedBuildingId(buildingId)
    setSelectedNodeId(`building-${buildingId}`)
  }, [])

  const handleDialogAssetsUpdated = useCallback((buildingId: number, updatedAssets: Asset[]) => {
    setAssets((prev) => [...prev.filter((a) => a.building_id !== buildingId), ...updatedAssets])
  }, [setAssets])

  const handleToggleBuildingExpanded = useCallback((buildingId: number) => {
    commitGridCanvasUpdate((prev) => ({
      ...prev,
      expandedBuildingId: prev.expandedBuildingId === buildingId ? null : buildingId,
    }))
  }, [commitGridCanvasUpdate])

  // The run panel lives on the diagram and isometric views; the network tree replaces the canvas.
  const handleViewChange = useCallback((next: CanvasView) => {
    setView(next)
    if (next === 'network') {
      setShowSimulationPanel(false)
      setSelectedNodeId(null)
    }
  }, [])

  const handleRunPanelToggle = useCallback(() => {
    setShowSimulationPanel((open) => !open)
    setView((current) => (current === 'network' ? 'diagram' : current))
    setSelectedNodeId(null)
  }, [])

  // The list behind the title's environment switcher; without it the switcher shows only this one.
  useEffect(() => {
    if (!token) return
    let live = true
    getEnvironments(token)
      .then((list) => {
        if (live) setEnvironments(list)
      })
      .catch(() => undefined)
    return () => {
      live = false
    }
  }, [token])

  const handleLecCreated = useCallback(async () => {
    if (!token) return
    setLecs(await getLecs(token, envId))
  }, [envId, setLecs, token])

  const rebuildFromImport = useCallback((updated: Environment) => {
    const nextConfig = buildSystemConfig(buildings, assets, updated)
    setEnv(updated)
    resetHistory(nextConfig)
    setGridCanvasState(extractGridCanvasState(updated))
    setSimulationRows(extractStoredSimulationRows(updated))
    setBuildingInfo(extractStoredBuildingInfo(updated, String(buildings[0]?.id ?? ''), buildings[0]?.name))
    setRunConfig(extractStoredRunConfig(updated))
  }, [assets, buildings, resetHistory, setBuildingInfo, setEnv, setGridCanvasState, setRunConfig, setSimulationRows])

  const metadataPicker = useFilePicker({
    accept: '.json,application/json',
    inputLabel: 'Import environment metadata',
    onSelect: (file) => void mutations.handleImportMetadata(file, rebuildFromImport),
  })

  // ── Derived values ────────────────────────────────────────────────────────
  const simulationDraftDefaults = useMemo(
    () => (env && config ? buildSimulationDraftDefaults(env, config, buildingInfo) : null),
    [env, config, buildingInfo],
  )
  const effectiveSelectedSimulationRowId = selectedSimulationRowId ?? simulationRows[0]?.id ?? null
  const latestCompletedRun = effectiveSelectedSimulationRowId
    ? getLatestCompletedRunForRow(environmentRuns, effectiveSelectedSimulationRowId)
    : null
  const floatingToolbarStyle = useMemo(
    () => (showSimulationPanel ? { bottom: `${simulationPanelHeight + 24}px` } : undefined),
    [showSimulationPanel, simulationPanelHeight],
  )
  const plannerLiveSnapshot = useMemo((): PlannerLiveSnapshot => ({
    hasCompletedRun: latestCompletedRun != null,
    pvGenerationKw: latestCompletedRun?.series?.pv.at(-1) ?? null,
    batterySocPct:
      latestCompletedRun?.series?.soc.at(-1) != null
        ? Number(((latestCompletedRun.series.soc.at(-1) ?? 0) * 100).toFixed(1))
        : null,
    buildingDemandKw: latestCompletedRun?.series?.demand.at(-1) ?? null,
  }), [latestCompletedRun])

  const lecsWithColors = useMemo(
    () => lecs.map((lec, index) => ({
      id: lec.id,
      name: lec.name,
      building_ids: lec.building_ids ?? [],
      transformer_capacity_kw: lec.transformer_capacity_kw ?? 0,
      color: `hsl(${(index * 60) % 360}, 65%, 55%)`,
    })),
    [lecs],
  )

  const suggestions = useMemo(
    () => (gridCanvasState ? generateSuggestions(buildings, gridCanvasState, gridCanvasState.dismissed_suggestions ?? []) : []),
    [buildings, gridCanvasState],
  )
  const latestRuns = useMemo(
    () => [...environmentRuns].sort((a, b) => b.created_at.localeCompare(a.created_at)),
    [environmentRuns],
  )

  if (status === 'loading' || loading || !minDone) {
    return <EnvLoadingBar />
  }
  if (!env || !config || !gridCanvasState) return null

  const selectedState = selectedNodeId && LEGACY_CONFIG_NODE_IDS.includes(selectedNodeId)
    ? (config.nodeStates[selectedNodeId] ?? createDefaultNodeState())
    : null
  const selectedLec = lecs.find((l) => l.id === selectedLecId) ?? null
  const selectedBuilding = buildings.find((building) => building.id === selectedBuildingId) ?? null

  const getNodeLabel = (nodeId: string) => {
    const customLabel = config.nodeStates[nodeId]?.label?.trim()
    if (nodeId.startsWith('lec-')) {
      const lec = lecs.find((item) => item.id === Number(nodeId.slice(4)))
      return lec?.name || customLabel || nodeId
    }
    return customLabel || DEFAULT_LABEL_MAP[nodeId] || nodeId
  }

  const nodeMenuState = nodeMenu ? (config.nodeStates[nodeMenu.nodeId] ?? createDefaultNodeState()) : null
  const nodeMenuKind = nodeMenu
    ? nodeMenu.nodeId.startsWith('lec-') ? 'lecNode' : (KIND_MAP[nodeMenu.nodeId] ?? 'electricityDemandNode')
    : null
  const nodeCanDelete =
    !!nodeMenu && nodeMenu.nodeId !== 'grid' && nodeMenu.nodeId !== 'elecDemand' && nodeMenu.nodeId !== 'heatDemand'
  const inspectedBuilding = selectedNodeId?.startsWith('building-')
    ? (buildings.find((building) => `building-${building.id}` === selectedNodeId) ?? null)
    : null

  const nodeMenuNearby: NearbyNode[] = (() => {
    if (!nodeMenu || !nodeMenu.nodeId.startsWith('building-')) return []
    const allPositions = { ...gridCanvasState.buildingNodePositions, ...gridCanvasState.nodePositions }
    const sourcePos = allPositions[nodeMenu.nodeId]
    if (!sourcePos) return []
    const gridScale = gridCanvasState.grid_scale_meters || 10
    const connectedTargets = new Set(
      gridCanvasState.customEdges
        .filter((e) => e.source === nodeMenu.nodeId || e.target === nodeMenu.nodeId)
        .map((e) => (e.source === nodeMenu.nodeId ? e.target : e.source)),
    )
    return buildings
      .map((b) => {
        const candidateId = `building-${b.id}`
        if (candidateId === nodeMenu.nodeId || connectedTargets.has(candidateId)) return null
        const candidatePos = allPositions[candidateId]
        if (!candidatePos) return null
        return { id: candidateId, label: b.name, dist: calculateDistance(sourcePos, candidatePos, gridScale) }
      })
      .filter((x): x is { id: string; label: string; dist: number } => x !== null)
      .sort((a, b) => a.dist - b.dist)
      .slice(0, 3)
      .map((x) => ({ id: x.id, label: x.label, distance: formatDistance(x.dist) }))
  })()

  const handleSuggestionApply = (suggestion: Suggestion) => {
    if (suggestion.action?.type === 'connect') {
      grid.handleConnectToNode(suggestion.action.sourceId, suggestion.action.targetId)
    }
  }

  const handleSuggestionDismiss = (suggestionId: string) => {
    commitGridCanvasUpdate((prev) => ({
      ...prev,
      dismissed_suggestions: [...(prev.dismissed_suggestions ?? []), suggestionId],
    }))
  }

  const handleBulkAction = (action: BulkAction) => {
    if (selectedNodeIds.length < 2) return
    const allPositions = { ...gridCanvasState.buildingNodePositions, ...gridCanvasState.nodePositions }
    const gridScale = gridCanvasState.grid_scale_meters || 10

    if (action === 'connect-chain') {
      for (const edge of connectInChain(selectedNodeIds, allPositions, gridScale)) grid.handleCustomEdgeCreate(edge)
    } else if (action === 'arrange-grid') {
      const newPositions = arrangeInGrid(selectedNodeIds, allPositions)
      commitGridCanvasUpdate((prev) => ({ ...prev, buildingNodePositions: { ...prev.buildingNodePositions, ...newPositions } }))
    } else if (action === 'distribute') {
      const newPositions = distributeEvenly(selectedNodeIds, allPositions)
      commitGridCanvasUpdate((prev) => ({ ...prev, buildingNodePositions: { ...prev.buildingNodePositions, ...newPositions } }))
    } else if (action === 'save-template') {
      templates.requestSaveTemplate(selectedNodeIds)
    }
  }

  return (
    <div className="flex h-full flex-col overflow-hidden bg-(--surface-bg)">
        <EnvironmentEditorToolbar
          title={env.name}
          status={env.status}
          tabs={<EnvironmentTabs homeHref={returnTo ?? undefined} />}
          environments={environments.length > 0 ? environments : [env]}
          currentId={env.id}
          runPanelOpen={showSimulationPanel}
          updatingStatus={mutations.isUpdatingStatus}
          onEnvironmentSelect={(nextId) => {
            if (nextId !== env.id) router.push(`/environments/${nextId}`)
          }}
          onSearchOpen={openCommandPalette}
          onRunPanelToggle={handleRunPanelToggle}
          onVisualizationOpen={() => router.push(`/environments/${env.id}/visualization`)}
          onCompareRunsOpen={() => router.push(`/environments/${env.id}/compare`)}
          onStatusToggle={() => void mutations.handleStatusToggle()}
          onRename={() => mutations.setRenameOpen(true)}
          disabledRenaming={mutations.isRenaming}
          onImportMetadata={metadataPicker.open}
          onExportMetadata={mutations.handleExportMetadata}
          onDelete={() => void mutations.handleDeleteEnvironment()}
        />
        {/* The canvas frame: every floating panel below is placed inside it. */}
        <div className="relative mx-2.5 mb-2.5 min-h-0 flex-1 overflow-hidden rounded-xl border border-(--border-default) bg-(--surface-canvas)">
          {metadataPicker.input}

          {showNetworkView ? (
            <NetworkTreeView
              buildings={buildings}
              lecs={lecs}
              customEdges={gridCanvasState.customEdges}
              selectedNodeId={selectedNodeId}
              onNodeSelect={handleNodeSelect}
            />
          ) : (
            <>
              {/* The diagram stays mounted under the isometric view, so switching back keeps its viewport. */}
              <div inert={view === 'isometric'} className="size-full">
              <EnergySystemFlow
                buildings={buildings}
                assets={assets}
                gridCanvasState={gridCanvasState}
                selectedNodeId={selectedNodeId}
                liveSnapshot={plannerLiveSnapshot}
                lecs={lecs}
                activeLecId={activeLecId}
                hoveredLecId={hoveredLecId}
                onNodeSelect={handleNodeSelect}
                onNodeContextMenu={handleNodeContextMenu}
                onNodePositionChange={grid.handleNodePositionChange}
                onNodeSizeChange={grid.handleNodeSizeChange}
                onCustomEdgeCreate={grid.handleCustomEdgeCreate}
                onCustomEdgeDelete={grid.handleCustomEdgeDelete}
                onNodesDelete={grid.handleNodesDelete}
                onOpenBuilding={handleOpenBuilding}
                onToggleBuildingExpanded={handleToggleBuildingExpanded}
                onAddBuildingAtPosition={grid.handleAddBuildingAtPosition}
                onCreateLec={() => setShowCreateLecDialog(true)}
                onOrganizeGrid={grid.handleOrganizeGrid}
                onDropNode={grid.handleDropNode}
                onSelectionChange={setSelectedNodeIds}
                onPaneClick={closeAllPanels}
              />
              </div>

              {view === 'isometric' && (
                <IsometricSiteView
                  className="look-grid absolute inset-0 z-20 size-full"
                  buildings={buildings}
                  assets={assets}
                  lecs={lecs}
                  gridCanvasState={gridCanvasState}
                  selectedNodeId={selectedNodeId}
                  onNodeSelect={handleNodeSelect}
                />
              )}

              {buildings.length === 0 && (
                <div className="pointer-events-none absolute inset-0 z-20 flex items-center justify-center">
                  <EmptyState
                    size="compact"
                    icon={<Building2 aria-hidden="true" />}
                    title="No buildings yet"
                    description="Drag a building from the palette on the left, or right-click the canvas to add one."
                    className="pointer-events-auto rounded-lg border border-(--border-subtle) bg-(--surface-bg) px-8 py-6 shadow-float"
                  />
                </div>
              )}

              <div className="pointer-events-none absolute left-2.5 top-2.5 z-30 flex flex-col items-start gap-2">
                <SiteSummaryCard buildings={buildings} assets={assets} lecs={lecs} className="pointer-events-auto" />
                {view === 'diagram' && !showSimulationPanel && <DragPalette closeSignal={panelCloseSignal} />}
              </div>

              {view === 'diagram' && !showSimulationPanel && selectedNodeIds.length >= 2 && (
                <div className="pointer-events-none absolute bottom-16 left-1/2 z-40 -translate-x-1/2">
                  <MultiSelectToolbar count={selectedNodeIds.length} onAction={handleBulkAction} />
                </div>
              )}

              {view === 'diagram' && (
                <FloatingCanvasToolbar
                  className={cn('absolute left-1/2 z-40 -translate-x-1/2', !showSimulationPanel && 'bottom-2.5')}
                  style={floatingToolbarStyle}
                  onUndo={handleUndo}
                  onRedo={handleRedo}
                  canUndo={canUndo}
                  canRedo={canRedo}
                  onOrganizeGrid={grid.handleOrganizeGrid}
                />
              )}

              {nodeMenu && nodeMenuState && nodeMenuKind && (
                <NodeContextMenu
                  x={nodeMenu.x}
                  y={nodeMenu.y}
                  label={getNodeLabel(nodeMenu.nodeId)}
                  canDelete={nodeCanDelete}
                  enabled={nodeMenuState.enabled}
                  showConnectNearby={nodeMenu.nodeId.startsWith('building-')}
                  showToggle={!nodeMenu.nodeId.startsWith('building-')}
                  nearbyNodes={nodeMenuNearby}
                  onClose={() => setNodeMenu(null)}
                  onEdit={() => {
                    const menuNodeId = nodeMenu.nodeId
                    if (menuNodeId.startsWith('building-')) {
                      const buildingId = Number(menuNodeId.slice('building-'.length))
                      if (Number.isFinite(buildingId)) {
                        setSelectedBuildingId(buildingId)
                        setSelectedNodeId(menuNodeId)
                      }
                    } else {
                      setSelectedNodeId(menuNodeId)
                    }
                    setNodeMenu(null)
                  }}
                  onToggle={() => {
                    handleToggle(nodeMenu.nodeId)
                    setSelectedNodeId(null)
                    setNodeMenu(null)
                  }}
                  onConnectNearby={() => grid.handleConnectNearby(nodeMenu.nodeId)}
                  onConnectTo={(targetId) => grid.handleConnectToNode(nodeMenu.nodeId, targetId)}
                  onSaveAsTemplate={nodeMenu.nodeId.startsWith('building-') ? () => templates.requestSaveTemplate([nodeMenu.nodeId]) : undefined}
                  onDelete={() => void handleDeleteNode(nodeMenu.nodeId)}
                />
              )}

              {selectedNodeId && selectedState && !showSimulationPanel && !nodeMenu && (
                <div className="absolute right-[50px] top-2.5 z-20">
                  <PropertiesPanel
                    nodeId={selectedNodeId}
                    nodeKind={KIND_MAP[selectedNodeId] ?? 'electricityDemandNode'}
                    nodeLabel={getNodeLabel(selectedNodeId)}
                    state={selectedState}
                    onClose={() => setSelectedNodeId(null)}
                    onChange={handleChange}
                    onToggle={handleToggle}
                    onUploadFile={(nodeId, category, file) => void mutations.handleNodeFileUpload(nodeId, category, file)}
                  />
                </div>
              )}

              {inspectedBuilding && !showSimulationPanel && !nodeMenu && (
                <aside aria-label="Selection" className="absolute right-[50px] top-2.5 z-20 flex max-h-[calc(100%-20px)] w-72">
                  <BuildingInspector
                    building={inspectedBuilding}
                    assets={assets.filter((asset) => asset.building_id === inspectedBuilding.id)}
                    lec={lecs.find((lec) => (lec.building_ids ?? []).includes(inspectedBuilding.id)) ?? null}
                    runs={latestRuns}
                    onClose={() => setSelectedNodeId(null)}
                    onOpenDetails={() => handleOpenBuilding(inspectedBuilding.id)}
                    onRun={handleRunPanelToggle}
                    onCompare={() => router.push(`/environments/${env.id}/compare`)}
                    onExport={mutations.handleExportMetadata}
                  />
                </aside>
              )}

              <AnimatePresence initial={false}>
                {showSimulationPanel && (
                  <motion.div
                    key="simulation-panel"
                    className="pointer-events-none absolute inset-x-3 bottom-3 z-50"
                    initial={{ opacity: 0, y: 24 }}
                    animate={{ opacity: 1, y: 0 }}
                    exit={{ opacity: 0, y: 24 }}
                    transition={{ duration: 0.2, ease: [0.22, 1, 0.36, 1] }}
                  >
                    <div className="pointer-events-auto">
                      <BuildingSimulationPanel
                        initialRows={simulationRows}
                        environmentRuns={environmentRuns}
                        initialDraft={simulationDraftDefaults ?? undefined}
                        initialRunConfig={runConfig}
                        visualizationHref={`/environments/${env.id}/visualization`}
                        onRowsChange={setSimulationRows}
                        onRunSimulations={handleRunSimulations}
                        onHeightChange={setSimulationPanelHeight}
                        onSelectedRowChange={setSelectedSimulationRowId}
                        onClose={() => {
                          setShowSimulationPanel(false)
                          setSelectedNodeId(null)
                        }}
                      />
                    </div>
                  </motion.div>
                )}
              </AnimatePresence>
            </>
          )}

          <div className="pointer-events-none absolute bottom-2.5 left-2.5 z-30 flex items-end gap-3" style={floatingToolbarStyle}>
            <CanvasViewToggle view={view} onViewChange={handleViewChange} className="pointer-events-auto" />
            {!showNetworkView && !showSimulationPanel && (buildings.length > 0 || suggestions.length > 0) && (
              <SuggestionPanel
                suggestions={suggestions}
                summary={{
                  buildingCount: buildings.length,
                  lecCount: lecs.length,
                  totalCapacityKw: lecs.reduce((sum, l) => sum + (l.transformer_capacity_kw ?? 0), 0),
                }}
                onApply={handleSuggestionApply}
                onDismiss={handleSuggestionDismiss}
                closeSignal={panelCloseSignal}
              />
            )}
          </div>
        {!showSimulationPanel && !showNetworkView && (
          <EditorDock
            lecs={lecsWithColors}
            activeLecId={activeLecId}
            hoveredLecId={hoveredLecId}
            onHoverLec={setHoveredLecId}
            onSelectLec={setActiveLecId}
            templates={templates.savedTemplates}
            onApplyTemplate={templates.applyTemplate}
            onDeleteTemplate={templates.deleteTemplate}
            onEditTemplate={templates.requestEditTemplate}
            selectedCount={selectedNodeIds.length}
            onSaveTemplate={() => templates.requestSaveTemplate(selectedNodeIds)}
            onCreateLec={() => setShowCreateLecDialog(true)}
            closeSignal={panelCloseSignal}
            onOpen={() => setSelectedNodeId(null)}
          />
        )}
      </div>

      {selectedLec && (
        <LecDetailDialog
          lec={selectedLec}
          envId={envId}
          token={token}
          onClose={closeAll}
          onLecUpdated={() => {
            getLecs(token, envId).then(setLecs).catch(() => undefined)
          }}
          buildingInfo={buildingInfo}
          onBuildingInfoChange={setBuildingInfo}
        />
      )}
      {selectedBuilding && (
        <BuildingDetailDialog
          building={selectedBuilding}
          token={token}
          onClose={() => setSelectedBuildingId(null)}
          onAssetsUpdated={handleDialogAssetsUpdated}
          buildingInfo={buildingInfo}
          onBuildingInfoChange={setBuildingInfo}
        />
      )}

      <CreateLecDialog
        open={showCreateLecDialog}
        envId={envId}
        token={token}
        buildings={buildings}
        onClose={() => setShowCreateLecDialog(false)}
        onSuccess={handleLecCreated}
      />

      <SaveTemplateDialog
        open={templates.pendingTemplateSave !== null}
        onClose={() => templates.setPendingTemplateSave(null)}
        onSave={templates.confirmSaveTemplate}
      />

      <EditTemplateDialog
        template={templates.editingTemplate}
        onClose={() => templates.setEditingTemplate(null)}
        onSave={templates.confirmEditTemplate}
      />

      <RenameEnvironmentDialog
        open={mutations.renameOpen}
        currentName={env.name}
        onClose={() => mutations.setRenameOpen(false)}
        onSave={(name) => mutations.submitRename(name)}
        isSaving={mutations.isRenaming}
      />
    </div>
  )
}

