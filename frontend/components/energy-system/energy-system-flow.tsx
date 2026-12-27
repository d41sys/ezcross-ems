'use client'

import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  Background,
  BackgroundVariant,
  Controls,
  ReactFlow,
  type Connection,
  type NodeChange,
  type OnNodeDrag,
  type ReactFlowInstance,
  type XYPosition,
  useEdgesState,
  useNodesState,
} from '@xyflow/react'
import '@xyflow/react/dist/style.css'

import { Alert } from '@/components/ui'
import { AlignmentGuides, computeSnapResult, EMPTY_ACTIVE_SNAP, type ActiveSnap, type AlignmentGuide } from './alignment-guides'
import { computeSchematicAutoLayout } from './auto-layout'
import {
  normalizeEdgeCarrier,
  validateSchematicConnection,
  type SchematicConnectionCode,
} from './connection-rules'
import {
  buildSchematicRunResultsFromRun,
  hasSchematicRunResults,
  mapRunResultsToDiagram,
  type SchematicRunResults,
} from './diagram-results-overlay'
import { FloatingCanvasToolbar } from './floating-canvas-toolbar'
import type { LECItem } from './lec-filter-panel'
import type { Asset, Building } from '@/lib/api'
import type { GridCanvasCustomEdge, GridCanvasNodeSize, GridCanvasState } from '@/lib/environment-metadata'
import { CanvasContextMenu } from './canvas-context-menu'
import { EdgeContextMenu } from './edge-context-menu'
import {
  NODE_TYPES,
  EDGE_TYPES,
  DEFAULT_EDGE_OPTIONS,
  FLOW_COLORS,
  FIT_VIEW_OPTIONS,
  FLOW_CANVAS_STYLE,
  BACKGROUND_STYLE,
  CONTROLS_STYLE,
  CONTROLS_LABELS,
  LEC_HIGHLIGHT_COLORS,
} from './flow-constants'
import type {
  EnergyFlowEdge,
  EnergyFlowNode,
  FlowLec,
  PlannerLiveSnapshot,
  SystemConfig,
} from './flow-types'
import {
  buildGridCanvasEdges,
  buildGridCanvasNodes,
  buildGridCanvasPositions,
  buildGuidedEdges,
  buildGuidedLayoutPositions,
  buildNodes,
  deleteGridCanvasCustomEdges,
  extractCompletedBusSizeUpdates,
  makeGridCanvasConnectionEdge,
  mergeGridCanvasNodeUpdates,
  resolveGuidedDropPosition,
  isPersistedGridCanvasNode,
} from './flow-builders'

// ── Re-exports (preserve the module's public API for existing importers/tests) ──
export type { SystemConfig, PlannerLiveSnapshot, SchematicRunResults }

const EMPTY_LECS: FlowLec[] = []

function resolveCustomEdgeCarriers(
  builtEdges: EnergyFlowEdge[],
  canvasNodes: readonly EnergyFlowNode[],
  customEdges: readonly GridCanvasCustomEdge[],
): EnergyFlowEdge[] {
  if (customEdges.length === 0) return builtEdges
  const customEdgeIds = new Set(customEdges.map((edge) => edge.id))
  const nodeById = new Map(canvasNodes.map((node) => [node.id, node]))

  return builtEdges.map((edge) => {
    if (!customEdgeIds.has(edge.id)) return edge
    const currentCarrier = edge.data?.carrier
    if (currentCarrier && currentCarrier !== 'conductor') return edge
    return {
      ...edge,
      data: {
        ...edge.data,
        carrier: normalizeEdgeCarrier(edge, nodeById),
      },
    }
  })
}

interface ConnectionFeedback {
  code: SchematicConnectionCode
  reason: string
}

interface EnergySystemFlowProps {
  buildings: Building[]
  assets: Asset[]
  gridCanvasState: GridCanvasState
  selectedNodeId: string | null
  liveSnapshot?: PlannerLiveSnapshot | null
  /** Optional simulation/run results mapped onto schematic nodes and edges when the Results overlay is toggled on. */
  diagramResults?: SchematicRunResults | null
  /** Controlled visibility of the Results overlay. Omit to let the canvas manage toggle state locally. */
  showResultsOverlay?: boolean
  /** Initial Results overlay state when uncontrolled. Defaults to `false`. */
  defaultShowResultsOverlay?: boolean
  onToggleResultsOverlay?: (next: boolean) => void
  /** Incrementing trigger allowing an external toolbar to run the schematic auto-layout. */
  autoLayoutTrigger?: number
  /** Monotonic version counter incremented when external state (e.g. Undo/Redo) should override cached node positions. */
  positionSyncVersion?: number
  /** Show the built-in schematic toolbar (Auto layout + Results overlay). Set `false` when an external FloatingCanvasToolbar owns these controls. */
  showToolbar?: boolean
  lecs?: FlowLec[]
  activeLecId?: number | null
  hoveredLecId?: number | null
  onNodeSelect: (id: string) => void
  onNodeContextMenu?: (nodeId: string, position: XYPosition) => void
  onNodePositionChange?: (positions: Record<string, XYPosition>) => void
  onNodeSizeChange?: (sizes: Record<string, GridCanvasNodeSize>) => void
  onCustomEdgeCreate?: (edge: GridCanvasCustomEdge) => void
  onCustomEdgeDelete?: (edgeIds: string[]) => void
  onNodesDelete?: (nodeIds: string[]) => void
  onOpenBuilding: (buildingId: number) => void
  onToggleBuildingExpanded: (buildingId: number) => void
  onNodeDoubleClick?: (nodeId: string) => void
  onAddBuildingAtPosition?: (position: XYPosition) => void
  onCreateLec?: () => void
  onOrganizeGrid?: () => void
  onAutoLayout?: (positions: Record<string, XYPosition>) => void
  onOpenTemplates?: () => void
  onDropNode?: (type: string, position: XYPosition) => void
  onSelectionChange?: (nodeIds: string[]) => void
  onPaneClick?: () => void
  /** Right offset (px) for the bottom-right zoom controls when a right-side inspector panel is open. */
  controlsRightPx?: number
  /** Bottom offset (px) for the bottom-right zoom controls when the bottom experiments drawer is open. */
  controlsBottomPx?: number
}

export {
  buildGridCanvasEdges,
  buildGridCanvasNodes,
  buildGridCanvasPositions,
  buildGuidedEdges,
  buildGuidedLayoutPositions,
  buildNodes,
  computeSchematicAutoLayout,
  deleteGridCanvasCustomEdges,
  extractCompletedBusSizeUpdates,
  makeGridCanvasConnectionEdge,
  mapRunResultsToDiagram,
  mergeGridCanvasNodeUpdates,
  resolveGuidedDropPosition,
  validateSchematicConnection,
}

export const EnergySystemFlow = React.memo(function EnergySystemFlow({
  buildings,
  assets,
  gridCanvasState,
  selectedNodeId,
  liveSnapshot = null,
  diagramResults,
  showResultsOverlay: controlledShowResultsOverlay,
  defaultShowResultsOverlay = false,
  onToggleResultsOverlay,
  autoLayoutTrigger,
  positionSyncVersion,
  showToolbar = true,
  lecs = EMPTY_LECS,
  activeLecId: controlledActiveLecId = null,
  hoveredLecId: controlledHoveredLecId = null,
  onNodeSelect,
  onNodeContextMenu,
  onNodePositionChange,
  onNodeSizeChange,
  onCustomEdgeCreate,
  onCustomEdgeDelete,
  onNodesDelete,
  onOpenBuilding,
  onToggleBuildingExpanded,
  onNodeDoubleClick,
  onAddBuildingAtPosition,
  onCreateLec,
  onOrganizeGrid,
  onAutoLayout,
  onOpenTemplates,
  onDropNode,
  onSelectionChange,
  onPaneClick,
  controlsRightPx,
  controlsBottomPx,
}: EnergySystemFlowProps) {
  const nodeTypes = useMemo(() => NODE_TYPES, [])
  const edgeTypes = useMemo(() => EDGE_TYPES, [])
  const [flowInstance, setFlowInstance] = useState<ReactFlowInstance<EnergyFlowNode, EnergyFlowEdge> | null>(null)
  const [alignmentGuides, setAlignmentGuides] = useState<AlignmentGuide[]>([])
  const activeSnapRef = useRef<ActiveSnap>(EMPTY_ACTIVE_SNAP)
  const [canvasContextMenu, setCanvasContextMenu] = useState<{ x: number; y: number; canvasPosition: XYPosition } | null>(null)
  const [edgeContextMenu, setEdgeContextMenu] = useState<{ x: number; y: number; edgeId: string; distance?: number; cableType?: 'overhead' | 'underground' | 'submarine' } | null>(null)
  const [connectionFeedback, setConnectionFeedback] = useState<ConnectionFeedback | null>(null)
  const lastFeedbackKeyRef = useRef<string | null>(null)
  const [uncontrolledShowResultsOverlay, setUncontrolledShowResultsOverlay] = useState(defaultShowResultsOverlay)
  const hoveredLecId = controlledHoveredLecId
  const activeLecId = controlledActiveLecId

  const initialNodes = buildGridCanvasNodes({
    buildings,
    assets,
    gridCanvasState,
    selectedNodeId,
    onOpenBuilding,
    onToggleBuildingExpanded,
  })
  const [nodes, setNodes, onNodesChange] = useNodesState<EnergyFlowNode>(initialNodes)
  const [edges, setEdges, onEdgesChange] = useEdgesState<EnergyFlowEdge>(
    resolveCustomEdgeCarriers(
      buildGridCanvasEdges(buildings, gridCanvasState.customEdges, gridCanvasState.deletedEdgeIds),
      initialNodes,
      gridCanvasState.customEdges,
    ),
  )
  const latestNodesRef = useRef<EnergyFlowNode[]>(nodes)
  const latestEdgesRef = useRef<EnergyFlowEdge[]>(edges)
  const lastAppliedSyncVersionRef = useRef<number | undefined>(positionSyncVersion)

  const effectiveDiagramResults = useMemo<SchematicRunResults | null>(() => {
    if (diagramResults !== undefined) return diagramResults
    return buildSchematicRunResultsFromRun(null, liveSnapshot, buildings)
  }, [buildings, diagramResults, liveSnapshot])

  const hasResultsData = useMemo(
    () => hasSchematicRunResults(effectiveDiagramResults),
    [effectiveDiagramResults],
  )

  const showResultsOverlay =
    controlledShowResultsOverlay !== undefined
      ? controlledShowResultsOverlay
      : uncontrolledShowResultsOverlay

  const activeResultsOverlay = showResultsOverlay && hasResultsData

  const handleToggleResultsOverlay = useCallback(() => {
    if (!hasResultsData) return
    const next = !showResultsOverlay
    if (controlledShowResultsOverlay === undefined) {
      setUncontrolledShowResultsOverlay(next)
    }
    onToggleResultsOverlay?.(next)
  }, [controlledShowResultsOverlay, hasResultsData, onToggleResultsOverlay, showResultsOverlay])

  // Assign each LEC a distinct status token colour (cycles after 6 communities)
  const lecsWithColors: LECItem[] = useMemo(() => {
    return (lecs ?? []).map((lec, index) => ({
      id: lec.id,
      name: lec.name,
      building_ids: lec.building_ids ?? [],
      transformer_capacity_kw: lec.transformer_capacity_kw ?? 0,
      color: LEC_HIGHLIGHT_COLORS[index % LEC_HIGHLIGHT_COLORS.length],
    }))
  }, [lecs])

  // Build a map of building ID → LEC color and LEC ID → building ID set for O(1) lookups
  const { buildingLecColorMap, lecBuildingSetById } = useMemo(() => {
    const colorMap: Record<number, string> = {}
    const buildingSets = new Map<number, Set<number>>()
    lecsWithColors.forEach((lec) => {
      const set = new Set<number>()
      lec.building_ids.forEach((buildingId) => {
        colorMap[buildingId] = lec.color
        set.add(buildingId)
      })
      buildingSets.set(lec.id, set)
    })
    return { buildingLecColorMap: colorMap, lecBuildingSetById: buildingSets }
  }, [lecsWithColors])

  useEffect(() => {
    latestNodesRef.current = nodes
  }, [nodes])

  useEffect(() => {
    latestEdgesRef.current = edges
  }, [edges])

  // Auto-dismiss transient connection refusal feedback after 5 seconds.
  useEffect(() => {
    if (!connectionFeedback) return
    const timer = window.setTimeout(() => {
      lastFeedbackKeyRef.current = null
      setConnectionFeedback(null)
    }, 5000)
    return () => window.clearTimeout(timer)
  }, [connectionFeedback])

  // Apply LEC filter styling (hover glow, filter opacity)
  useEffect(() => {
    const hoveredBuildings = hoveredLecId !== null ? lecBuildingSetById.get(hoveredLecId) : undefined
    const activeBuildings = activeLecId !== null ? lecBuildingSetById.get(activeLecId) : undefined

    setNodes((prevNodes) =>
      prevNodes.map((node) => {
        if (!node.id.startsWith('building-')) return node

        const buildingId = parseInt(node.id.replace('building-', ''), 10)
        const lecColor = buildingLecColorMap[buildingId]

        const belongsToHovered = Boolean(lecColor && hoveredBuildings?.has(buildingId))
        const belongsToActive = Boolean(lecColor && activeBuildings?.has(buildingId))

        let style = node.style ?? {}
        let data = node.data

        if (belongsToHovered && !activeLecId) {
          data = { ...data, lecHighlightColor: lecColor }
          style = { ...style, opacity: 1, transition: 'opacity 0.3s ease' }
        } else if (activeLecId && belongsToActive) {
          data = { ...data, lecHighlightColor: lecColor }
          style = { ...style, opacity: 1, transition: 'opacity 0.3s ease' }
        } else if (activeLecId && !belongsToActive) {
          data = { ...data, lecHighlightColor: undefined }
          style = { ...style, opacity: 0.25, transition: 'opacity 0.3s ease' }
        } else {
          data = { ...data, lecHighlightColor: undefined }
          style = { ...style, opacity: 1, transition: 'opacity 0.3s ease' }
        }

        return { ...node, style, data }
      }),
    )
  }, [hoveredLecId, activeLecId, buildingLecColorMap, lecBuildingSetById, setNodes])

  useEffect(() => {
    const nextNodes = buildGridCanvasNodes({
      buildings,
      assets,
      gridCanvasState,
      selectedNodeId,
      onOpenBuilding,
      onToggleBuildingExpanded,
    })
    const isLayoutReset =
      Object.keys(gridCanvasState.buildingNodePositions).length === 0 &&
      Object.keys(gridCanvasState.nodePositions).length === 0
    const shouldForcePositionSync =
      positionSyncVersion !== undefined &&
      positionSyncVersion !== lastAppliedSyncVersionRef.current
    if (shouldForcePositionSync) {
      lastAppliedSyncVersionRef.current = positionSyncVersion
    }
    setNodes((currentNodes) =>
      isLayoutReset || shouldForcePositionSync
        ? nextNodes
        : mergeGridCanvasNodeUpdates(currentNodes, nextNodes),
    )
    setEdges(
      resolveCustomEdgeCarriers(
        buildGridCanvasEdges(buildings, gridCanvasState.customEdges, gridCanvasState.deletedEdgeIds),
        nextNodes,
        gridCanvasState.customEdges,
      ),
    )
  }, [assets, buildings, gridCanvasState, onOpenBuilding, onToggleBuildingExpanded, positionSyncVersion, selectedNodeId, setEdges, setNodes])

  useEffect(() => {
    setNodes((currentNodes) => {
      const anyNeedsUpdate = currentNodes.some((n) => n.selected !== (n.id === selectedNodeId))
      if (!anyNeedsUpdate) return currentNodes
      return currentNodes.map((node) => {
        const nextSelected = node.id === selectedNodeId
        return node.selected === nextSelected ? node : { ...node, selected: nextSelected }
      })
    })
  }, [selectedNodeId, setNodes])

  useEffect(() => {
    if (!flowInstance) return
    const timeout = window.setTimeout(() => {
      void flowInstance.fitView({ padding: 0.42, duration: 350, minZoom: 0.5, maxZoom: 1.15 })
    }, 30)
    return () => window.clearTimeout(timeout)
  }, [flowInstance, nodes.length])

  // Derive overlay-decorated nodes & edges without mutating the underlying site model.
  const displayGraph = useMemo(() => {
    if (!activeResultsOverlay) {
      return { nodes, edges }
    }
    const mapped = mapRunResultsToDiagram(nodes, edges, effectiveDiagramResults)
    return { nodes: mapped.nodes, edges: mapped.edges }
  }, [activeResultsOverlay, edges, effectiveDiagramResults, nodes])

  const handleAutoLayout = useCallback(() => {
    const layout = computeSchematicAutoLayout(latestNodesRef.current, latestEdgesRef.current)
    latestNodesRef.current = layout.nodes
    setNodes(layout.nodes)

    const persistedPositions: Record<string, XYPosition> = {}
    for (const [nodeId, position] of Object.entries(layout.positions)) {
      if (isPersistedGridCanvasNode(nodeId)) {
        persistedPositions[nodeId] = position
      }
    }

    if (onAutoLayout) {
      onAutoLayout(layout.positions)
    } else if (onNodePositionChange) {
      onNodePositionChange(persistedPositions)
    } else if (onOrganizeGrid) {
      onOrganizeGrid()
    }

    if (flowInstance) {
      void flowInstance.fitView({ ...FIT_VIEW_OPTIONS, duration: 250 })
    }
  }, [flowInstance, onAutoLayout, onNodePositionChange, onOrganizeGrid, setNodes])

  const lastAutoLayoutTriggerRef = useRef<number | undefined>(autoLayoutTrigger)
  useEffect(() => {
    if (autoLayoutTrigger === undefined || autoLayoutTrigger === lastAutoLayoutTriggerRef.current) {
      return
    }
    lastAutoLayoutTriggerRef.current = autoLayoutTrigger
    handleAutoLayout()
  }, [autoLayoutTrigger, handleAutoLayout])

  const clearConnectionFeedback = useCallback(() => {
    if (lastFeedbackKeyRef.current !== null) {
      lastFeedbackKeyRef.current = null
      setConnectionFeedback(null)
    }
  }, [])

  const reportConnectionRejection = useCallback((code: SchematicConnectionCode, reason: string) => {
    const key = `${code}:${reason}`
    if (lastFeedbackKeyRef.current === key) return
    lastFeedbackKeyRef.current = key
    setConnectionFeedback({ code, reason })
  }, [])

  const isValidConnection = useCallback(
    (connection: Connection | EnergyFlowEdge) => {
      const validation = validateSchematicConnection(
        connection,
        latestNodesRef.current,
        latestEdgesRef.current,
      )
      if (!validation.valid) {
        reportConnectionRejection(validation.code, validation.reason)
        return false
      }
      clearConnectionFeedback()
      return true
    },
    [clearConnectionFeedback, reportConnectionRejection],
  )

  const handleConnectStart = useCallback(() => {
    clearConnectionFeedback()
  }, [clearConnectionFeedback])

  const handleNodeClick = useCallback((_: React.MouseEvent, node: { id: string }) => onNodeSelect(node.id), [onNodeSelect])
  const handleNodeDoubleClick = useCallback((_: React.MouseEvent, node: { id: string }) => {
    onNodeDoubleClick?.(node.id)
    if (node.id.startsWith('building-')) {
      const buildingId = parseInt(node.id.replace('building-', ''), 10)
      if (!isNaN(buildingId)) onOpenBuilding(buildingId)
    }
  }, [onNodeDoubleClick, onOpenBuilding])
  const handleNodeContext = useCallback((event: React.MouseEvent, node: { id: string }) => {
    event.preventDefault()
    onNodeContextMenu?.(node.id, { x: event.clientX, y: event.clientY })
  }, [onNodeContextMenu])
  const handleNodesChange = useCallback((changes: NodeChange<EnergyFlowNode>[]) => {
    onNodesChange(changes)
    const sizeUpdates = extractCompletedBusSizeUpdates(changes)
    if (Object.keys(sizeUpdates).length > 0) {
      onNodeSizeChange?.(sizeUpdates)
    }
  }, [onNodeSizeChange, onNodesChange])
  const handlePaneClick = useCallback(() => {
    onNodeSelect('')
    setCanvasContextMenu(null)
    setEdgeContextMenu(null)
    onPaneClick?.()
  }, [onNodeSelect, onPaneClick])

  const handleSelectionChange = useCallback(({ nodes: selectedNodes }: { nodes: EnergyFlowNode[] }) => {
    const ids = selectedNodes.map((n) => n.id).filter((id) => id.startsWith('building-'))
    onSelectionChange?.(ids)
  }, [onSelectionChange])

  const handleEdgeContextMenu = useCallback((event: React.MouseEvent, edge: { id: string }) => {
    event.preventDefault()
    const customEdge = gridCanvasState.customEdges.find((e) => e.id === edge.id)
    setEdgeContextMenu({
      x: event.clientX,
      y: event.clientY,
      edgeId: edge.id,
      distance: customEdge?.distance_meters,
      cableType: customEdge?.cable_type,
    })
  }, [gridCanvasState.customEdges])

  const handlePaneContextMenu = useCallback((event: React.MouseEvent | MouseEvent) => {
    event.preventDefault()
    if (!flowInstance) return

    const clientX = 'clientX' in event ? event.clientX : 0
    const clientY = 'clientY' in event ? event.clientY : 0
    const target = event.target as HTMLElement
    const bounds = target.getBoundingClientRect()

    const position = flowInstance.screenToFlowPosition({
      x: clientX - bounds.left,
      y: clientY - bounds.top,
    })

    setCanvasContextMenu({
      x: clientX,
      y: clientY,
      canvasPosition: position,
    })
  }, [flowInstance])

  const handleConnect = useCallback((connection: Connection) => {
    const validation = validateSchematicConnection(
      connection,
      latestNodesRef.current,
      latestEdgesRef.current,
    )
    if (!validation.valid) {
      reportConnectionRejection(validation.code, validation.reason)
      return
    }
    clearConnectionFeedback()

    const allPositions = {
      ...gridCanvasState.buildingNodePositions,
      ...gridCanvasState.nodePositions,
    }
    const customEdge = makeGridCanvasConnectionEdge(
      connection,
      allPositions,
      gridCanvasState.grid_scale_meters || 10,
    )
    if (!customEdge) return
    onCustomEdgeCreate?.(customEdge)
  }, [clearConnectionFeedback, gridCanvasState, onCustomEdgeCreate, reportConnectionRejection])

  const handleEdgesDelete = useCallback((deletedEdges: EnergyFlowEdge[]) => {
    const allIds = deletedEdges.map((edge) => edge.id)
    if (allIds.length > 0) {
      onCustomEdgeDelete?.(allIds)
    }
  }, [onCustomEdgeDelete])
  const handleNodesDelete = useCallback((deletedNodes: EnergyFlowNode[]) => {
    const ids = deletedNodes.map((n) => n.id)
    if (ids.length > 0) {
      onNodesDelete?.(ids)
    }
  }, [onNodesDelete])
  const handleInit = useCallback((instance: ReactFlowInstance<EnergyFlowNode, EnergyFlowEdge>) => {
    setFlowInstance(instance)
  }, [])
  const handleNodeDrag: OnNodeDrag<EnergyFlowNode> = useCallback((_, draggedNode) => {
    const zoom = flowInstance?.getViewport().zoom ?? 1
    const { result, nextActiveSnap } = computeSnapResult(draggedNode, latestNodesRef.current, zoom, activeSnapRef.current)
    activeSnapRef.current = nextActiveSnap
    setAlignmentGuides(result.guides)
  }, [flowInstance])
  const handleNodeDragStop: OnNodeDrag<EnergyFlowNode> = useCallback((_, draggedNode) => {
    const zoom = flowInstance?.getViewport().zoom ?? 1
    const { result } = computeSnapResult(draggedNode, latestNodesRef.current, zoom, activeSnapRef.current)
    activeSnapRef.current = EMPTY_ACTIVE_SNAP
    setAlignmentGuides([])
    if (result.guides.length > 0) {
      setNodes((prev) => prev.map((n) => n.id === draggedNode.id ? { ...n, position: result.position } : n))
    }
    if (!onNodePositionChange) return
    const finalPos = result.guides.length > 0 ? result.position : draggedNode.position
    const positionMap = latestNodesRef.current.reduce<Record<string, XYPosition>>((acc, node) => {
      const pos = node.id === draggedNode.id ? finalPos : node.position
      if (!isPersistedGridCanvasNode(node.id)) return acc
      acc[node.id] = pos
      return acc
    }, {})
    onNodePositionChange(positionMap)
  }, [flowInstance, setNodes, onNodePositionChange])

  const reactFlowWrapper = useRef<HTMLDivElement>(null)

  const handleDragOver = useCallback((event: React.DragEvent) => {
    event.preventDefault()
    event.dataTransfer.dropEffect = 'copy'
  }, [])

  const handleDrop = useCallback((event: React.DragEvent) => {
    event.preventDefault()
    const nodeType = event.dataTransfer.getData('application/ezcross-node-type')
    if (!nodeType || !flowInstance || !onDropNode) return

    const position = flowInstance.screenToFlowPosition({
      x: event.clientX,
      y: event.clientY,
    })

    onDropNode(nodeType, position)
  }, [flowInstance, onDropNode])

  return (
    <div
      ref={reactFlowWrapper}
      className="relative w-full h-full"
      onDragOver={handleDragOver}
      onDrop={handleDrop}
    >
      <ReactFlow
        nodes={displayGraph.nodes}
        edges={displayGraph.edges}
        ariaLabelConfig={CONTROLS_LABELS}
        nodeTypes={nodeTypes}
        edgeTypes={edgeTypes}
        isValidConnection={isValidConnection}
        onConnectStart={handleConnectStart}
        onNodesChange={handleNodesChange}
        onEdgesChange={onEdgesChange}
        onNodeClick={handleNodeClick}
        onNodeDoubleClick={handleNodeDoubleClick}
        onNodeContextMenu={handleNodeContext}
        onNodeDrag={handleNodeDrag}
        onNodeDragStop={handleNodeDragStop}
        onConnect={handleConnect}
        onEdgesDelete={handleEdgesDelete}
        onNodesDelete={handleNodesDelete}
        onEdgeContextMenu={handleEdgeContextMenu}
        onSelectionChange={handleSelectionChange}
        onPaneClick={handlePaneClick}
        onPaneContextMenu={handlePaneContextMenu}
        onInit={handleInit}
        selectionOnDrag
        fitView
        fitViewOptions={FIT_VIEW_OPTIONS}
        minZoom={0.45}
        maxZoom={1.8}
        proOptions={{ hideAttribution: true }}
        className="relative z-10"
        style={FLOW_CANVAS_STYLE}
        defaultEdgeOptions={DEFAULT_EDGE_OPTIONS}
      >
        <AlignmentGuides guides={alignmentGuides} />
        <Background variant={BackgroundVariant.Dots} gap={20} size={1.5} color={FLOW_COLORS.grid} style={BACKGROUND_STYLE} />

        <Controls
          position="bottom-right"
          showInteractive={false}
          style={{
            ...CONTROLS_STYLE,
            right: `calc(var(--agent-w, 0px) + ${controlsRightPx ?? 0}px)`,
            ...(controlsBottomPx != null ? { bottom: controlsBottomPx } : {}),
          }}
          className="transition-[right,bottom] duration-150 [&_button]:size-7!"
        />
      </ReactFlow>

      {connectionFeedback && (
        <div className="pointer-events-none absolute top-12 left-1/2 z-40 w-full max-w-md -translate-x-1/2 px-3">
          <Alert
            key={`${connectionFeedback.code}:${connectionFeedback.reason}`}
            variant="warning"
            size="compact"
            role="status"
            aria-live="polite"
            dismissible
            onDismiss={clearConnectionFeedback}
            className="pointer-events-auto rounded-[8px] shadow-none"
            title="Connection refused"
            description={connectionFeedback.reason}
          />
        </div>
      )}

      {showToolbar && (
        <FloatingCanvasToolbar
          showHistory={false}
          onAutoLayout={handleAutoLayout}
          showResultsOverlay={activeResultsOverlay}
          hasResultsData={hasResultsData}
          onToggleResultsOverlay={handleToggleResultsOverlay}
          className="absolute bottom-2.5 right-[calc(var(--agent-w,0px)+3.5rem)] z-30"
        />
      )}

      {canvasContextMenu && (
        <CanvasContextMenu
          x={canvasContextMenu.x}
          y={canvasContextMenu.y}
          onAddBuilding={() => onAddBuildingAtPosition?.(canvasContextMenu.canvasPosition)}
          onOrganizeGrid={handleAutoLayout}
          onOpenTemplates={onOpenTemplates}
          onCreateLec={onCreateLec}
          onZoomToFit={() => flowInstance?.fitView(FIT_VIEW_OPTIONS)}
          onClose={() => setCanvasContextMenu(null)}
        />
      )}

      {edgeContextMenu && (
        <EdgeContextMenu
          x={edgeContextMenu.x}
          y={edgeContextMenu.y}
          edgeId={edgeContextMenu.edgeId}
          distance={edgeContextMenu.distance}
          cableType={edgeContextMenu.cableType}
          onAddWaypoint={() => {
            const edge = gridCanvasState.customEdges.find((e) => e.id === edgeContextMenu.edgeId)
            if (!edge) return
            const allPos = { ...gridCanvasState.buildingNodePositions, ...gridCanvasState.nodePositions }
            const sp = allPos[edge.source]
            const tp = allPos[edge.target]
            if (!sp || !tp) return
            const existingWaypoints = edge.waypoints ?? []
            const midpoint = { x: (sp.x + tp.x) / 2, y: (sp.y + tp.y) / 2 }
            onCustomEdgeDelete?.([edge.id])
            onCustomEdgeCreate?.({ ...edge, waypoints: [...existingWaypoints, midpoint] })
            setEdgeContextMenu(null)
          }}
          onSetCableType={(type) => {
            const edge = gridCanvasState.customEdges.find((e) => e.id === edgeContextMenu.edgeId)
            if (!edge) return
            onCustomEdgeDelete?.([edge.id])
            onCustomEdgeCreate?.({ ...edge, cable_type: type })
            setEdgeContextMenu(null)
          }}
          onDelete={() => {
            onCustomEdgeDelete?.([edgeContextMenu.edgeId])
            setEdgeContextMenu(null)
          }}
          onClose={() => setEdgeContextMenu(null)}
        />
      )}
    </div>
  )
})
