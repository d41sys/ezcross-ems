import type { NodeState } from '@/components/energy-system/types'
import type {
  BuildingInfoState,
  EnvironmentMetadata,
  GridCanvasAnnotation,
  GridCanvasCustomEdge,
  GridCanvasNodeSize,
  GridCanvasPosition,
  GridCanvasState,
  GridCanvasTool,
  RunSimulationConfig,
  SimulationRow,
  StoredCanvasState,
  StoredVisualizationRunState,
} from '@/types/environment-metadata'

/** Minimal structural types replacing the circular import of `Environment` from api.ts */
type EnvironmentLike = { metadata: EnvironmentMetadata | null }
type EnvironmentWithName = { metadata: EnvironmentMetadata | null; name: string }

export type {
  BuildingInfoState,
  EnvironmentMetadata,
  GridCanvasCustomEdge,
  GridCanvasNodeSize,
  GridCanvasPosition,
  GridCanvasState,
  RunSimulationConfig,
  SimulationRow,
  StoredCanvasState,
  StoredVisualizationRunState,
}

export const CURRENT_GRID_CANVAS_LAYOUT_VERSION = 3

function asRecord(value: unknown): Record<string, unknown> | null {
  return value && typeof value === 'object' && !Array.isArray(value)
    ? value as Record<string, unknown>
    : null
}

function asPosition(value: unknown): GridCanvasPosition | null {
  const record = asRecord(value)
  if (!record || typeof record.x !== 'number' || typeof record.y !== 'number') return null
  return { x: record.x, y: record.y }
}

function asGridCanvasTool(value: unknown): GridCanvasTool {
  return value === 'text' || value === 'shape' || value === 'arrow' ? value : 'select'
}

function asAnnotation(value: unknown): GridCanvasAnnotation | null {
  const record = asRecord(value)
  if (!record || typeof record.id !== 'string' || typeof record.type !== 'string') return null

  if (record.type === 'text') {
    const position = asPosition(record.position)
    if (!position || typeof record.text !== 'string') return null
    return { id: record.id, type: 'text', position, text: record.text }
  }

  if (record.type === 'highlight') {
    const position = asPosition(record.position)
    const size = asRecord(record.size)
    if (
      !position ||
      !size ||
      typeof size.width !== 'number' ||
      typeof size.height !== 'number'
    ) {
      return null
    }
    return {
      id: record.id,
      type: 'highlight',
      position,
      size: { width: size.width, height: size.height },
      ...(typeof record.label === 'string' ? { label: record.label } : {}),
    }
  }

  if (record.type === 'arrow') {
    if (typeof record.source !== 'string' || typeof record.target !== 'string') return null
    return {
      id: record.id,
      type: 'arrow',
      source: record.source,
      target: record.target,
      ...(typeof record.label === 'string' ? { label: record.label } : {}),
    }
  }

  return null
}

function asPositionMap(value: unknown): Record<string, GridCanvasPosition> {
  const record = asRecord(value)
  if (!record) return {}

  return Object.fromEntries(
    Object.entries(record).flatMap(([key, position]) => {
      const parsed = asPosition(position)
      return parsed ? [[key, parsed]] : []
    }),
  )
}

function asNodeSize(value: unknown): GridCanvasNodeSize | null {
  const record = asRecord(value)
  if (!record || typeof record.width !== 'number') return null
  return {
    width: record.width,
    ...(typeof record.height === 'number' ? { height: record.height } : {}),
  }
}

function asNodeSizeMap(value: unknown): Record<string, GridCanvasNodeSize> {
  const record = asRecord(value)
  if (!record) return {}

  return Object.fromEntries(
    Object.entries(record).flatMap(([key, size]) => {
      const parsed = asNodeSize(size)
      return parsed ? [[key, parsed]] : []
    }),
  )
}

function asCustomEdge(value: unknown): GridCanvasCustomEdge | null {
  const record = asRecord(value)
  if (
    !record ||
    typeof record.id !== 'string' ||
    typeof record.source !== 'string' ||
    typeof record.sourceHandle !== 'string' ||
    typeof record.target !== 'string' ||
    typeof record.targetHandle !== 'string'
  ) {
    return null
  }

  const edge: GridCanvasCustomEdge = {
    id: record.id,
    source: record.source,
    sourceHandle: record.sourceHandle,
    target: record.target,
    targetHandle: record.targetHandle,
  }

  // Optional v2 fields
  if (typeof record.distance_meters === 'number') {
    edge.distance_meters = record.distance_meters
  }
  if (typeof record.label === 'string') {
    edge.label = record.label
  }
  if (record.cable_type === 'overhead' || record.cable_type === 'underground' || record.cable_type === 'submarine') {
    edge.cable_type = record.cable_type
  }
  if (typeof record.voltage_level === 'number') {
    edge.voltage_level = record.voltage_level
  }
  if (typeof record.max_capacity_kw === 'number') {
    edge.max_capacity_kw = record.max_capacity_kw
  }
  if (Array.isArray(record.waypoints)) {
    edge.waypoints = record.waypoints.flatMap((wp) => {
      const pos = asPosition(wp)
      return pos ? [pos] : []
    })
  }

  return edge
}

function getEnvironmentMetadata(environment: EnvironmentLike | null): EnvironmentMetadata {
  const metadata = asRecord(environment?.metadata)
  return metadata ? metadata as unknown as EnvironmentMetadata : {}
}

export function extractStoredCanvasState(environment: EnvironmentLike): StoredCanvasState | null {
  const metadata = getEnvironmentMetadata(environment)
  const canvasState = asRecord(metadata.canvas_state)
  if (!canvasState) return null

  return {
    hasPv: typeof canvasState.hasPv === 'boolean' ? canvasState.hasPv : false,
    hasBess: typeof canvasState.hasBess === 'boolean' ? canvasState.hasBess : false,
    hasHeatPump: typeof canvasState.hasHeatPump === 'boolean' ? canvasState.hasHeatPump : false,
    hasBoiler: typeof canvasState.hasBoiler === 'boolean' ? canvasState.hasBoiler : false,
    nodeStates: asRecord(canvasState.nodeStates) as Record<string, NodeState> ?? {},
    nodePositions: asRecord(canvasState.nodePositions) as Record<string, { x: number; y: number }> ?? {},
  }
}

export function extractGridCanvasState(environment: EnvironmentLike): GridCanvasState {
  const metadata = getEnvironmentMetadata(environment)
  const stored = asRecord(metadata.grid_canvas_state)
  if (!stored) {
    return {
      version: 1,
      layoutVersion: CURRENT_GRID_CANVAS_LAYOUT_VERSION,
      buildingNodePositions: {},
      nodePositions: {},
      nodeSizes: {},
      customEdges: [],
      deletedEdgeIds: [],
      deletedNodeIds: [],
      expandedBuildingId: null,
      selectedTool: 'select',
      annotations: [],
    }
  }
  const layoutVersion =
    typeof stored.layoutVersion === 'number' ? stored.layoutVersion : 0
  const canReuseStoredPositions = layoutVersion === CURRENT_GRID_CANVAS_LAYOUT_VERSION

  return {
    version: (typeof stored.version === 'number' && (stored.version === 1 || stored.version === 2)) ? stored.version : 1,
    layoutVersion: CURRENT_GRID_CANVAS_LAYOUT_VERSION,
    buildingNodePositions: canReuseStoredPositions
      ? asPositionMap(stored.buildingNodePositions)
      : {},
    nodePositions: canReuseStoredPositions ? asPositionMap(stored.nodePositions) : {},
    nodeSizes: canReuseStoredPositions ? asNodeSizeMap(stored.nodeSizes) : {},
    customEdges: canReuseStoredPositions && Array.isArray(stored.customEdges)
      ? stored.customEdges.flatMap((edge) => {
          const parsed = asCustomEdge(edge)
          return parsed ? [parsed] : []
        })
      : [],
    deletedEdgeIds: canReuseStoredPositions && Array.isArray(stored.deletedEdgeIds)
      ? stored.deletedEdgeIds.filter((id): id is string => typeof id === 'string')
      : [],
    deletedNodeIds: canReuseStoredPositions && Array.isArray(stored.deletedNodeIds)
      ? stored.deletedNodeIds.filter((id): id is string => typeof id === 'string')
      : [],
    expandedBuildingId:
      typeof stored.expandedBuildingId === 'number' ? stored.expandedBuildingId : null,
    selectedTool: asGridCanvasTool(stored.selectedTool),
    annotations: Array.isArray(stored.annotations)
      ? stored.annotations.flatMap((item) => {
          const parsed = asAnnotation(item)
          return parsed ? [parsed] : []
        })
      : [],
    grid_scale_meters: typeof stored.grid_scale_meters === 'number' ? stored.grid_scale_meters : undefined,
    viewport: ((): { zoom: number; center: GridCanvasPosition } | undefined => {
      const vp = asRecord(stored.viewport)
      if (!vp) return undefined
      const center = asPosition(vp.center)
      if (typeof vp.zoom !== 'number' || !center) return undefined
      return { zoom: vp.zoom, center }
    })(),
  }
}

export function serializeGridCanvasState(state: GridCanvasState): GridCanvasState {
  const serialized: GridCanvasState = {
    version: state.version || 1,
    layoutVersion: CURRENT_GRID_CANVAS_LAYOUT_VERSION,
    buildingNodePositions: { ...state.buildingNodePositions },
    nodePositions: { ...state.nodePositions },
    nodeSizes: { ...state.nodeSizes },
    customEdges: state.customEdges.map((edge) => ({ ...edge })),
    deletedEdgeIds: [...state.deletedEdgeIds],
    deletedNodeIds: [...state.deletedNodeIds],
    expandedBuildingId: state.expandedBuildingId,
    selectedTool: state.selectedTool,
    annotations: state.annotations.map((annotation) => ({ ...annotation })),
  }

  if (state.grid_scale_meters !== undefined) {
    serialized.grid_scale_meters = state.grid_scale_meters
  }
  if (state.viewport !== undefined) {
    serialized.viewport = { ...state.viewport, center: { ...state.viewport.center } }
  }

  return serialized
}

export function extractStoredBuildingInfo(
  environment: EnvironmentWithName,
  fallbackGroupId: string,
  fallbackName?: string,
): BuildingInfoState {
  const metadata = getEnvironmentMetadata(environment)
  const stored = asRecord(metadata.building_info) ?? {}

  return {
    name:
      typeof stored.name === 'string'
        ? stored.name
        : fallbackName ?? environment.name,
    groupBuildingId:
      typeof stored.groupBuildingId === 'string'
        ? stored.groupBuildingId
        : fallbackGroupId,
    address: typeof stored.address === 'string' ? stored.address : '',
    useThermalDemand:
      typeof stored.useThermalDemand === 'boolean'
        ? stored.useThermalDemand
        : true,
    parameterFileName:
      typeof stored.parameterFileName === 'string' ? stored.parameterFileName : '',
    parameterFilePath:
      typeof stored.parameterFilePath === 'string' ? stored.parameterFilePath : undefined,
    weatherAddress:
      typeof stored.weatherAddress === 'string'
        ? stored.weatherAddress
        : 'Eindhoven Airport',
    retrofitPackage:
      typeof stored.retrofitPackage === 'string' ? stored.retrofitPackage : 'Basecase',
    retrofitParameters:
      typeof stored.retrofitParameters === 'string'
        ? stored.retrofitParameters
        : '5.25,3.5,1.43,0.5',
  }
}

function normalizeSimulationRow(row: Record<string, unknown>, index: number): SimulationRow {
  return {
    ...row,
    id: typeof row.id === 'string' ? row.id : String(index + 1),
    description: typeof row.description === 'string' ? row.description : '',
    year: typeof row.year === 'string' ? row.year : '2025',
    isThermal: typeof row.isThermal === 'string' ? row.isThermal : '0',
    retrofitPackage: typeof row.retrofitPackage === 'string' ? row.retrofitPackage : 'basecase',
    retrofitParameters: typeof row.retrofitParameters === 'string' ? row.retrofitParameters : '',
    pvFactor: typeof row.pvFactor === 'string' ? row.pvFactor : '0.00',
    batteryCapacity: typeof row.batteryCapacity === 'string' ? row.batteryCapacity : '0.00',
    batteryScale: typeof row.batteryScale === 'string' ? row.batteryScale : '1.00',
    batteryCycle: typeof row.batteryCycle === 'string' ? row.batteryCycle : '1',
    batteryUse: typeof row.batteryUse === 'string' ? row.batteryUse : '100',
    batteryRate: typeof row.batteryRate === 'string' ? row.batteryRate : '0.00',
    socMin: typeof row.socMin === 'string' ? row.socMin : '0.00',
    socMax: typeof row.socMax === 'string' ? row.socMax : '90.00',
    socLast: typeof row.socLast === 'string' ? row.socLast : '50.00',
    powerContract: typeof row.powerContract === 'string' ? row.powerContract : '0.00',
    chargeEff: typeof row.chargeEff === 'string' ? row.chargeEff : '95.00',
    dischargeEff: typeof row.dischargeEff === 'string' ? row.dischargeEff : '95.00',
    status: typeof row.status === 'string' ? row.status : 'pending',
  }
}

export function extractStoredSimulationRows(environment: EnvironmentLike): SimulationRow[] {
  const metadata = getEnvironmentMetadata(environment)
  if (!Array.isArray(metadata.simulation_rows)) return []

  return metadata.simulation_rows.flatMap((row, index) => {
    const value = asRecord(row)
    return value ? [normalizeSimulationRow(value, index)] : []
  })
}

export function serializeSimulationRows(rows: SimulationRow[]): SimulationRow[] {
  return rows.map((row) => ({ ...row }))
}

export function extractStoredRunConfig(environment: EnvironmentLike | null): RunSimulationConfig {
  const runState = extractStoredVisualizationRunState(environment)
  return {
    algorithm: runState.algorithm,
    selectedKpis: runState.selectedKpis,
  }
}

export function extractStoredVisualizationRunState(
  environment: EnvironmentLike | null,
): StoredVisualizationRunState {
  const metadata = getEnvironmentMetadata(environment)
  const stored = asRecord(metadata.visualization_run) ?? {}

  return {
    algorithm:
      typeof stored.algorithm === 'string' && stored.algorithm
        ? stored.algorithm
        : 'TROEF Building Model',
    selectedKpis: Array.isArray(stored.selectedKpis)
      ? stored.selectedKpis.filter((item): item is string => typeof item === 'string')
      : ['SC', 'SS', 'BESS', 'FP', 'Cap', 'Cost'],
    selectedIds: Array.isArray(stored.selectedIds)
      ? stored.selectedIds.filter((item): item is string => typeof item === 'string')
      : [],
    jobId: typeof stored.jobId === 'string' ? stored.jobId : undefined,
  }
}
