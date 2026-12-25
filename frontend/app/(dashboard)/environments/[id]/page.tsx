'use client'

import { startTransition, useCallback, useEffect, useMemo, useState, use } from 'react'
import { AnimatePresence, motion, useReducedMotion } from 'framer-motion'
import { useSession } from 'next-auth/react'
import dynamic from 'next/dynamic'
import { useRouter, useSearchParams } from 'next/navigation'
import { addBuildingToLec, getLecs, type Asset, type Environment } from '@/lib/api'
import { getBuildingProfiles } from '@/lib/api/comparisons'
import { BuildingEnvIcon, ConfirmDialog, EmptyState, useFilePicker, useToast } from '@/components/ui'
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
import type {
  PlannerLiveSnapshot,
  SystemConfig,
} from '@/components/energy-system/energy-system-flow'
import {
  buildSchematicRunResultsFromRun,
  hasSchematicRunResults,
} from '@/components/energy-system/diagram-results-overlay'
import { EnvironmentEditorToolbar } from '@/components/energy-system/environment-editor-toolbar'
import { CanvasViewToggle, type CanvasView } from '@/components/energy-system/canvas-view-toggle'
import { SiteSummary } from '@/components/energy-system/site-panels'
import { NetworkTreeView } from '@/components/energy-system/network-tree-view'
import { CreateLecDialog } from '@/components/energy-system/create-lec-dialog'
import { DeleteTargetDialog, type DeleteTarget } from '@/components/energy-system/delete-target-dialog'
import { calculateDistance, formatDistance } from '@/lib/spatial-utils'
import { generateSuggestions, type Suggestion } from '@/lib/spatial-suggestions'
import { connectInChain, arrangeInGrid, distributeEvenly } from '@/lib/bulk-operations'
import { SuggestionPanel } from '@/components/energy-system/suggestion-panel'
import { MultiSelectToolbar, type BulkAction } from '@/components/energy-system/multi-select-toolbar'
import { EditorDock } from '@/components/energy-system/editor-dock'
import { SaveTemplateDialog } from '@/components/energy-system/save-template-dialog'
import { EditTemplateDialog } from '@/components/energy-system/edit-template-dialog'
import { RenameEnvironmentDialog } from '@/components/energy-system/rename-environment-dialog'
import { FloatingCanvasToolbar } from '@/components/energy-system/floating-canvas-toolbar'
import { NodeContextMenu, type NearbyNode } from '@/components/energy-system/node-context-menu'
import { PropertiesPanel } from '@/components/energy-system/properties-panel'
import type { EnergyNodeKind } from '@/components/energy-system/types'
import { BuildingSimulationPanel, type SimulationScope } from '@/components/dashboard/building-workspace'
import { CopyEnvironmentDialog } from '@/components/dashboard/copy-environment-dialog'
import { useHeaderState } from '@/components/layout/header-state'
import { getLatestCompletedRunForRow } from '@/lib/simulation-runs'
import { useEnvironmentData } from './hooks/use-environment-data'
import { useCanvasHistory } from './hooks/use-canvas-history'
import { useEnvironmentAutosave } from './hooks/use-environment-autosave'
import { useEditorKeyboardShortcuts } from './hooks/use-editor-keyboard-shortcuts'
import { snapshotGridPositions, useGridCanvas } from './hooks/use-grid-canvas'
import { useEnvironmentMutations } from './hooks/use-environment-mutations'
import { useSpatialTemplates } from './hooks/use-spatial-templates'
import { useSimulationRun } from './hooks/use-simulation-run'

// Both canvases pull heavy client-only libraries (MapLibre WebGL, React Flow): load on demand in the browser.
const SiteMapView = dynamic(() => import('@/components/energy-system/site-map-view').then((m) => m.SiteMapView), { ssr: false })
const EnergySystemFlow = dynamic(() => import('@/components/energy-system/energy-system-flow').then((m) => m.EnergySystemFlow), { ssr: false })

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
  grid: 'Electricity grid',
  bess: 'Battery (BESS)',
  pv: 'Photovoltaic',
  heatPump: 'Heat pump',
  boiler: 'Gas boiler',
  elecDemand: 'Electricity demand',
  heatDemand: 'Heat demand',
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
  const [buildingEditorDirty, setBuildingEditorDirty] = useState(false)
  const [pendingEditorAction, setPendingEditorAction] = useState<(() => void) | null>(null)
  const [runScopeKey, setRunScopeKey] = useState<string | null>(null)
  const [selectedSimulationRowId, setSelectedSimulationRowId] = useState<string | null>(null)
  const [showSimulationPanel, setShowSimulationPanel] = useState(false)
  const [chosenView, setView] = useState<CanvasView | null>(null)
  const [showCreateLecDialog, setShowCreateLecDialog] = useState(false)
  const [nodeMenu, setNodeMenu] = useState<NodeMenuState | null>(null)
  const [copyOpen, setCopyOpen] = useState(false)
  const [deleteTarget, setDeleteTarget] = useState<DeleteTarget | null>(null)
  const reduceMotion = useReducedMotion()
  const [simulationPanelHeight, setSimulationPanelHeight] = useState(216)
  const [panelCloseSignal, setPanelCloseSignal] = useState(0)
  const [mapSearchOpen, setMapSearchOpen] = useState(false)
  const [showResultsOverlay, setShowResultsOverlay] = useState(false)
  const [autoLayoutTrigger, setAutoLayoutTrigger] = useState(0)
  const [positionSyncVersion, setPositionSyncVersion] = useState(0)

  const requestEditorAction = useCallback((action: () => void) => {
    if (buildingEditorDirty) setPendingEditorAction(() => action)
    else action()
  }, [buildingEditorDirty])


  const closeAllPanels = useCallback(() => {
    setPanelCloseSignal((p) => p + 1)
    setMapSearchOpen(false)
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
  const scopeOptions = useMemo<SimulationScope[]>(() => [
    ...buildings.map((building) => ({ kind: 'building' as const, id: building.id, name: building.name, buildingIds: [building.id] })),
    ...lecs.map((lec) => ({ kind: 'community' as const, id: lec.id, name: lec.name, buildingIds: lec.building_ids ?? [] })),
  ], [buildings, lecs])
  const runScope = scopeOptions.find((scope) => `${scope.kind}-${scope.id}` === runScopeKey)
  // Every environment can begin by placing its first building directly on the map.
  if (chosenView === null && !loading) setView('map')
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
  const { saveNow } = useEnvironmentAutosave({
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

  /** Buildings and communities take stored experiments with them, so those are asked about first. */
  const requestDeleteNode = useCallback(
    (nodeId: string) => {
      const building = buildings.find((item) => `building-${item.id}` === nodeId)
      const lec = lecs.find((item) => `lec-${item.id}` === nodeId)
      if (building) setDeleteTarget({ kind: 'building', id: building.id, name: building.name })
      else if (lec) setDeleteTarget({ kind: 'community', id: lec.id, name: lec.name })
      else {
        void handleDeleteNode(nodeId)
        return
      }
      setNodeMenu(null)
    },
    [buildings, handleDeleteNode, lecs],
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
    lecs,
    setEnv,
    setSimulationRows,
    setRunConfig,
    setEnvironmentRuns,
    startRunPolling,
  })

  const handleAutoLayoutTrigger = useCallback(() => {
    setAutoLayoutTrigger((count) => count + 1)
  }, [])

  const handleAutoLayoutApplied = useCallback(
    (positions: Record<string, { x: number; y: number }>) => {
      const before = gridCanvasState ? snapshotGridPositions(gridCanvasState) : {}
      const after: Record<string, { x: number; y: number }> = {}
      for (const [nodeId, pos] of Object.entries(positions)) {
        after[nodeId] = { x: pos.x, y: pos.y }
      }
      grid.handleApplyAutoLayout(after)
      commitConfigUpdate(
        (prev) => ({
          ...prev,
          nodePositions: after,
        }),
        { gridPositions: { before, after } },
      )
    },
    [commitConfigUpdate, grid, gridCanvasState],
  )

  const handleSchematicUndo = useCallback(() => {
    const restoredPositions = handleUndo()
    if (restoredPositions !== null) {
      grid.handleNodePositionChange(restoredPositions)
      setPositionSyncVersion((version) => version + 1)
    }
  }, [grid, handleUndo])

  const handleSchematicRedo = useCallback(() => {
    const restoredPositions = handleRedo()
    if (restoredPositions !== null) {
      grid.handleNodePositionChange(restoredPositions)
      setPositionSyncVersion((version) => version + 1)
    }
  }, [grid, handleRedo])

  // ── Keyboard shortcuts ────────────────────────────────────────────────────
  useEditorKeyboardShortcuts({
    selectedNodeId,
    onEscape: () => requestEditorAction(() => {
      setNodeMenu(null)
      setSelectedNodeId(null)
    }),
    onDelete: requestDeleteNode,
    onUndo: handleSchematicUndo,
    onRedo: handleSchematicRedo,
  })

  // Node menu (FloatingMenu / Radix) self-dismisses via its onClose → setNodeMenu(null).

  // ── Selection handlers ────────────────────────────────────────────────────
  const handleNodeSelect = useCallback((nodeId: string) => {
    const next = nodeId || null
    setNodeMenu(null)
    if (next === selectedNodeId) return
    requestEditorAction(() => {
      setBuildingEditorDirty(false)
      if (next?.startsWith('lec-')) setActiveLecId(Number(next.slice(4)))
      setPanelCloseSignal((p) => p + 1)
      setSelectedNodeId(next)
      if (showSimulationPanel && next) {
        const target = scopeOptions.find((scope) => next === `${scope.kind === 'building' ? 'building' : 'lec'}-${scope.id}`)
        setRunScopeKey(target ? `${target.kind}-${target.id}` : null)
      }
    })
  }, [requestEditorAction, scopeOptions, selectedNodeId, showSimulationPanel])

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
    handleNodeSelect(`building-${buildingId}`)
  }, [handleNodeSelect])

  const handleDialogAssetsUpdated = useCallback((buildingId: number, updatedAssets: Asset[]) => {
    setAssets((prev) => [...prev.filter((a) => a.building_id !== buildingId), ...updatedAssets])
  }, [setAssets])

  const handleToggleBuildingExpanded = useCallback((buildingId: number) => {
    commitGridCanvasUpdate((prev) => ({
      ...prev,
      expandedBuildingId: prev.expandedBuildingId === buildingId ? null : buildingId,
    }))
  }, [commitGridCanvasUpdate])

  // The run panel lives on the diagram and map views; the network tree replaces the canvas.
  const handleViewChange = useCallback((next: CanvasView) => {
    if (next !== 'network') {
      setView(next)
      return
    }
    requestEditorAction(() => {
      setBuildingEditorDirty(false)
      setView(next)
      setShowSimulationPanel(false)
      setSelectedNodeId(null)
    })
  }, [requestEditorAction])

  const handleRunPanelToggle = useCallback(() => requestEditorAction(() => {
    setBuildingEditorDirty(false)
    if (!showSimulationPanel) {
      const target = scopeOptions.find((scope) => selectedNodeId === `${scope.kind === 'building' ? 'building' : 'lec'}-${scope.id}`)
        ?? scopeOptions.find((scope) => scope.kind === 'community' && scope.id === activeLecId)
        ?? (buildings.length === 1 ? scopeOptions.find((scope) => scope.kind === 'building') : undefined)
      setRunScopeKey(target ? `${target.kind}-${target.id}` : null)
    }
    setShowSimulationPanel((open) => !open)
    setView((current) => (current === 'network' ? 'diagram' : current))
  }), [activeLecId, buildings.length, requestEditorAction, scopeOptions, selectedNodeId, showSimulationPanel])

  const loadProfiles = useCallback((buildingId: number) => getBuildingProfiles(token, buildingId), [token])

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
    () => (showSimulationPanel ? { bottom: `${simulationPanelHeight + 20}px` } : undefined),
    [showSimulationPanel, simulationPanelHeight],
  )
  const plannerLiveSnapshot = useMemo((): PlannerLiveSnapshot => ({
    hasCompletedRun: latestCompletedRun != null,
    pvGenerationKw: latestCompletedRun?.series?.pv?.at(-1) ?? null,
    batterySocPct:
      latestCompletedRun?.series?.soc?.at(-1) != null
        ? Number(((latestCompletedRun.series.soc.at(-1) ?? 0) * 100).toFixed(1))
        : null,
    buildingDemandKw: latestCompletedRun?.series?.demand?.at(-1) ?? null,
  }), [latestCompletedRun])

  const diagramResults = useMemo(
    () => buildSchematicRunResultsFromRun(latestCompletedRun, plannerLiveSnapshot, buildings),
    [buildings, latestCompletedRun, plannerLiveSnapshot],
  )
  const hasDiagramResults = useMemo(
    () => hasSchematicRunResults(diagramResults),
    [diagramResults],
  )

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

  const getNodeLabel = (nodeId: string) => {
    const customLabel = config.nodeStates[nodeId]?.label?.trim()
    if (nodeId.startsWith('building-')) {
      return buildings.find((building) => `building-${building.id}` === nodeId)?.name ?? nodeId
    }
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
  // The room the open inspector takes at the right edge, so the zoom controls, notices and tools stay beside it.
  const panelInsetPx = showSimulationPanel ? 0 : inspectedBuilding ? 410 : selectedNodeId && selectedState && !nodeMenu ? 330 : 0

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
    <div className="flex h-full flex-col overflow-hidden">
        {/* The canvas fills the environment pane; floating controls respect the navigation rail. */}
        <div className="relative min-h-0 flex-1 overflow-hidden">
          {metadataPicker.input}
        <EnvironmentEditorToolbar
          title={env.name}
          status={env.status}
          returnTo={returnTo ?? undefined}
          runPanelOpen={showSimulationPanel}
          updatingStatus={mutations.isUpdatingStatus}
          canCreateTemplate={buildings.length > 0}
          onCreateTemplate={() => templates.requestSaveTemplate(selectedNodeIds.length ? selectedNodeIds : buildings.map((building) => `building-${building.id}`))}
          onRunPanelToggle={handleRunPanelToggle}
          onCompareRunsOpen={() => router.push(`/environments/${env.id}/compare`)}
          onStatusToggle={() => void mutations.handleStatusToggle()}
          onRename={() => mutations.setRenameOpen(true)}
          onCopy={() => requestEditorAction(() => {
            // Discarded edits go with the panel that holds them.
            if (buildingEditorDirty) setSelectedNodeId(null)
            setCopyOpen(true)
          })}
          disabledRenaming={mutations.isRenaming}
          onImportMetadata={metadataPicker.open}
          onExportMetadata={mutations.handleExportMetadata}
          onDelete={() => setDeleteTarget({ kind: 'environment', id: env.id, name: env.name })}
        />

          {showNetworkView ? (
            <NetworkTreeView
              buildings={buildings}
              assets={assets}
              lecs={lecs}
              customEdges={gridCanvasState.customEdges}
              selectedNodeId={selectedNodeId}
              onNodeSelect={handleNodeSelect}
            />
          ) : (
            <>
              {/* The diagram stays mounted under the map view, so switching back keeps its viewport. */}
              <div inert={view === 'map'} className="size-full">
              <EnergySystemFlow
                buildings={buildings}
                assets={assets}
                gridCanvasState={gridCanvasState}
                selectedNodeId={selectedNodeId}
                liveSnapshot={plannerLiveSnapshot}
                diagramResults={diagramResults}
                showResultsOverlay={showResultsOverlay}
                onToggleResultsOverlay={setShowResultsOverlay}
                autoLayoutTrigger={autoLayoutTrigger}
                positionSyncVersion={positionSyncVersion}
                showToolbar={false}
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
                onAutoLayout={handleAutoLayoutApplied}
                onDropNode={grid.handleDropNode}
                onSelectionChange={setSelectedNodeIds}
                onPaneClick={closeAllPanels}
                controlsRightPx={panelInsetPx}
                controlsBottomPx={showSimulationPanel ? Math.max(simulationPanelHeight + 20, 200) : undefined}
              />
              </div>

              {view === 'map' && (
                <SiteMapView
                  className="absolute inset-0 z-20"
                  buildings={buildings}
                  assets={assets}
                  lecs={lecs}
                  centre={env}
                  selectedNodeId={selectedNodeId}
                  onNodeSelect={handleNodeSelect}
                  onNodeContextMenu={handleNodeContextMenu}
                  onPlaceBuilding={grid.handlePlaceBuilding}
                  searchOpen={mapSearchOpen}
                  onSearchClose={() => setMapSearchOpen(false)}
                  rightInsetPx={panelInsetPx}
                  onCreateBuilding={async (location) => {
                    if (buildingEditorDirty) throw new Error('Save or discard the current building edits before adding another building.')
                    await grid.handleCreateBuildingOnMap(location)
                  }}
                />
              )}

              {buildings.length === 0 && view === 'diagram' && (
                <div className="pointer-events-none absolute inset-0 z-20 flex items-center justify-center">
                  <EmptyState
                    size="compact"
                    icon={<BuildingEnvIcon aria-hidden="true" />}
                    title="No buildings yet"
                    description="Open Components to drag in a building, or right-click the diagram to add one. In Map view, right-click a mapped building and choose Add and configure."
                    className="pointer-events-auto rounded-[12px] border border-(--border-subtle) bg-(--surface-bg) px-8 py-6"
                  />
                </div>
              )}

              {view === 'diagram' && !showSimulationPanel && selectedNodeIds.length >= 2 && (
                <div className="pointer-events-none absolute bottom-16 left-1/2 z-40 -translate-x-1/2">
                  <MultiSelectToolbar count={selectedNodeIds.length} onAction={handleBulkAction} />
                </div>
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
                      if (Number.isFinite(buildingId)) handleOpenBuilding(buildingId)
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
                  onOpenRuns={nodeMenu.nodeId.startsWith('building-') ? () => requestEditorAction(() => {
                    setBuildingEditorDirty(false)
                    setRunScopeKey(`building-${nodeMenu.nodeId.slice(9)}`)
                    setSelectedNodeId(nodeMenu.nodeId)
                    setShowSimulationPanel(true)
                    setNodeMenu(null)
                  }) : undefined}
                  communities={lecs.filter((lec) => !(lec.building_ids ?? []).includes(Number(nodeMenu.nodeId.slice(9))))}
                  onAddToCommunity={nodeMenu.nodeId.startsWith('building-') ? (lecId) => {
                    const buildingId = Number(nodeMenu.nodeId.slice(9))
                    setNodeMenu(null)
                    void addBuildingToLec(token, lecId, buildingId)
                      .then((updated) => setLecs((current) => current.map((lec) => lec.id === updated.id ? updated : lec)))
                      .catch((error: unknown) => onError(error instanceof Error ? error.message : 'Could not add building to community'))
                  } : undefined}
                  onDelete={() => requestDeleteNode(nodeMenu.nodeId)}
                />
              )}

              <AnimatePresence mode="wait" initial={false}>
                {selectedNodeId && selectedState && !showSimulationPanel && !nodeMenu && (
                  <motion.div
                    key={`properties-${selectedNodeId}`}
                    className="absolute top-14 right-[calc(var(--agent-w,0px)+0.625rem)] z-20"
                    initial={reduceMotion ? false : { opacity: 0, x: 14, scale: 0.99 }}
                    animate={{ opacity: 1, x: 0, scale: 1 }}
                    exit={reduceMotion ? { opacity: 0 } : { opacity: 0, x: 10, scale: 0.99 }}
                    transition={reduceMotion ? { duration: 0 } : { duration: 0.16, ease: [0.22, 1, 0.36, 1] }}
                  >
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
                  </motion.div>
                )}
              </AnimatePresence>

              <AnimatePresence mode="wait" initial={false}>
                {inspectedBuilding && !showSimulationPanel && (
                  <motion.aside
                    key={`building-inspector-${inspectedBuilding.id}`}
                    aria-label="Selection"
                    className="absolute top-14 right-[calc(var(--agent-w,0px)+0.625rem)] bottom-2.5 z-30 flex w-[400px] max-w-[calc(100%-var(--side-w,0px)-var(--agent-w,0px)-4rem)] flex-col overflow-clip"
                    initial={reduceMotion ? false : { opacity: 0, x: 18, scale: 0.992 }}
                    animate={{ opacity: 1, x: 0, scale: 1 }}
                    exit={reduceMotion ? { opacity: 0 } : { opacity: 0, x: 14, scale: 0.992 }}
                    transition={reduceMotion ? { duration: 0 } : { duration: 0.16, ease: [0.22, 1, 0.36, 1] }}
                  >
                    <BuildingDetailDialog
                      key={inspectedBuilding.id}
                      embedded
                      building={inspectedBuilding}
                      mapLocation={env}
                      token={token}
                      onDirtyChange={setBuildingEditorDirty}
                      onClose={() => handleNodeSelect('')}
                      onAssetsUpdated={handleDialogAssetsUpdated}
                      onBuildingUpdated={(building) => setBuildings((current) => current.map((item) => item.id === building.id ? building : item))}
                      buildingInfo={buildingInfo}
                      onBuildingInfoChange={setBuildingInfo}
                      runs={latestRuns.filter((run) => {
                        const snapshot = run.input_metadata_snapshot
                        const scope = snapshot?.scope as SimulationScope | undefined
                        if (scope) return scope.buildingIds?.includes(inspectedBuilding.id) ?? (scope.kind === 'building' && scope.id === inspectedBuilding.id)
                        const info = snapshot?.building_info as { groupBuildingId?: string } | undefined
                        return info?.groupBuildingId === String(inspectedBuilding.id) || buildings.length === 1
                      })}
                      onOpenRun={(run) => router.push(`/environments/${env.id}/visualization?run_id=${run.id}`)}
                    />
                  </motion.aside>
                )}
              </AnimatePresence>

              <AnimatePresence initial={false}>
                {showSimulationPanel && (
                  <motion.div
                    key="simulation-panel"
                    className="pointer-events-none absolute right-[calc(var(--agent-w,0px)+0.625rem)] bottom-2.5 left-[calc(var(--side-w,0px)+0.625rem)] z-50"
                    initial={reduceMotion ? false : { opacity: 0, y: 16 }}
                    animate={{ opacity: 1, y: 0 }}
                    exit={reduceMotion ? { opacity: 0 } : { opacity: 0, y: 12 }}
                    transition={reduceMotion ? { duration: 0 } : { duration: 0.22, ease: [0.22, 1, 0.36, 1] }}
                  >
                    <div className="pointer-events-auto">
                      <BuildingSimulationPanel
                        scope={runScope}
                        scopeOptions={scopeOptions}
                        onScopeChange={(scope) => setRunScopeKey(`${scope.kind}-${scope.id}`)}
                        initialRows={simulationRows}
                        environmentRuns={environmentRuns}
                        initialDraft={simulationDraftDefaults ?? undefined}
                        initialRunConfig={runConfig}
                        visualizationHref={`/environments/${env.id}/visualization`}
                        onRowsChange={setSimulationRows}
                        onRunSimulations={handleRunSimulations}
                        onHeightChange={setSimulationPanelHeight}
                        onSelectedRowChange={setSelectedSimulationRowId}
                        loadProfiles={loadProfiles}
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

          {/* The bottom row takes the room left between the side panel and whatever is open on the right. Short of room its
              buttons drop their words, then the tools move to a line above. On the map the zoom stack lifts itself clear. */}
          <div
            className="@container pointer-events-none absolute bottom-2.5 left-[calc(var(--side-w,0px)+0.625rem)] z-30 transition-[right,bottom,left] duration-[220ms] ease-[cubic-bezier(0.22,1,0.36,1)] motion-reduce:transition-none"
            style={{ ...floatingToolbarStyle, right: `calc(var(--agent-w, 0px) + ${panelInsetPx}px + ${view === 'diagram' ? '3rem' : '0.625rem'})` }}
          >
            {/* wrap-reverse turns the cross axis round: items-start is the bottom edge */}
            <div className="flex flex-wrap-reverse items-start justify-between gap-2">
              {/* above the tools: the open suggestion list lies over them */}
              <div className="relative z-10 flex flex-wrap-reverse items-start gap-2">
                <CanvasViewToggle view={view} onViewChange={handleViewChange} className="pointer-events-auto" />
                <AnimatePresence initial={false}>
                  {!showNetworkView && !showSimulationPanel && (
                    <motion.div
                      key="suggestion-panel-layer"
                      initial={reduceMotion ? false : { opacity: 0, scale: 0.95 }}
                      animate={{ opacity: 1, scale: 1 }}
                      exit={reduceMotion ? { opacity: 0 } : { opacity: 0, scale: 0.95 }}
                      transition={reduceMotion ? { duration: 0 } : { duration: 0.16, ease: [0.22, 1, 0.36, 1] }}
                    >
                      <SuggestionPanel
                        suggestions={suggestions}
                        onApply={handleSuggestionApply}
                        onDismiss={handleSuggestionDismiss}
                        closeSignal={panelCloseSignal}
                      />
                    </motion.div>
                  )}
                </AnimatePresence>
              </div>
              {view === 'diagram' && (
                <FloatingCanvasToolbar
                  className="pointer-events-auto max-sm:hidden"
                  onUndo={handleSchematicUndo}
                  onRedo={handleSchematicRedo}
                  canUndo={canUndo}
                  canRedo={canRedo}
                  onOrganizeGrid={grid.handleOrganizeGrid}
                  onAutoLayout={handleAutoLayoutTrigger}
                  showResultsOverlay={showResultsOverlay}
                  hasResultsData={hasDiagramResults}
                  onToggleResultsOverlay={() => setShowResultsOverlay((current) => !current)}
                />
              )}
            </div>
          </div>
        {/* With the run panel open or in the network view there is no tools strip; the header then shows the AI agent button. */}
        <AnimatePresence initial={false}>
          {!showSimulationPanel && !showNetworkView && (
            <motion.div
              key="editor-dock-layer"
              className="pointer-events-none absolute inset-0 z-30"
              initial={reduceMotion ? false : { opacity: 0 }}
              animate={{ opacity: 1 }}
              exit={{ opacity: 0 }}
              transition={reduceMotion ? { duration: 0 } : { duration: 0.16, ease: [0.22, 1, 0.36, 1] }}
            >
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
                onOpen={() => { setMapSearchOpen(false); handleNodeSelect('') }}
                searchOpen={view === 'map' && mapSearchOpen}
                onSearch={view === 'map' ? () => setMapSearchOpen((open) => !open) : undefined}
                components={view === 'diagram'}
                installed={<SiteSummary buildings={buildings} assets={assets} lecs={lecs} />}
              />
            </motion.div>
          )}
        </AnimatePresence>
      </div>

      {selectedLec && (
        <LecDetailDialog
          lec={selectedLec}
          envId={envId}
          token={token}
          onClose={closeAll}
          onLecUpdated={() => {
            getLecs(token, envId)
              .then(setLecs)
              .catch(() => onError('Could not refresh energy communities.'))
          }}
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

      <ConfirmDialog
        open={pendingEditorAction !== null}
        onOpenChange={(open) => { if (!open) setPendingEditorAction(null) }}
        title="Discard unsaved asset changes?"
        description="Your saved configuration is unchanged. Discard these edits to continue."
        confirmLabel="Discard changes"
        cancelLabel="Keep editing"
        onConfirm={() => {
          const action = pendingEditorAction
          setPendingEditorAction(null)
          setBuildingEditorDirty(false)
          action?.()
        }}
      />

      {deleteTarget && (
        <DeleteTargetDialog
          envId={env.id}
          token={token}
          target={deleteTarget}
          onClose={() => setDeleteTarget(null)}
          onConfirm={() => deleteTarget.kind === 'environment'
            ? mutations.handleDeleteEnvironment()
            : handleDeleteNode(`${deleteTarget.kind === 'building' ? 'building' : 'lec'}-${deleteTarget.id}`)}
        />
      )}

      {copyOpen ? (
        <CopyEnvironmentDialog environment={env} token={token} beforeCopy={saveNow} onClose={() => setCopyOpen(false)} />
      ) : null}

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

