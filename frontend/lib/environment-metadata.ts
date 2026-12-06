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

const UNSAFE_OBJECT_KEYS = new Set(['__proto__', 'constructor', 'prototype'])

function isSafeObjectKey(key: string): boolean {
  return !UNSAFE_OBJECT_KEYS.has(key)
}

function isFiniteNumber(value: unknown): value is number {
  return typeof value === 'number' && Number.isFinite(value)
}

function isPositiveFiniteNumber(value: unknown): value is number {
  return isFiniteNumber(value) && value > 0
}

function isNonNegativeFiniteNumber(value: unknown): value is number {
  return isFiniteNumber(value) && value >= 0
}

function isNonEmptyString(value: unknown): value is string {
  return typeof value === 'string' && value.trim().length > 0
}

function copySafeRecord(record: Record<string, unknown>): Record<string, unknown> {
  const result: Record<string, unknown> = {}
  for (const [key, value] of Object.entries(record)) {
    if (!isSafeObjectKey(key)) continue
    result[key] = value
  }
  return result
}

function asRecord(value: unknown): Record<string, unknown> | null {
  return value && typeof value === 'object' && !Array.isArray(value)
    ? value as Record<string, unknown>
    : null
}

function asPosition(value: unknown): GridCanvasPosition | null {
  const record = asRecord(value)
  if (!record || !isFiniteNumber(record.x) || !isFiniteNumber(record.y)) return null
  return { x: record.x, y: record.y }
}

function asGridCanvasTool(value: unknown): GridCanvasTool {
  return value === 'text' || value === 'shape' || value === 'arrow' ? value : 'select'
}

function asAnnotation(value: unknown): GridCanvasAnnotation | null {
  const record = asRecord(value)
  if (!record || !isNonEmptyString(record.id) || typeof record.type !== 'string') return null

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
      !isPositiveFiniteNumber(size.width) ||
      !isPositiveFiniteNumber(size.height)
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
    if (!isNonEmptyString(record.source) || !isNonEmptyString(record.target)) return null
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

  const positions: Record<string, GridCanvasPosition> = {}
  for (const [key, position] of Object.entries(record)) {
    if (!isSafeObjectKey(key)) continue
    const parsed = asPosition(position)
    if (parsed) {
      positions[key] = parsed
    }
  }
  return positions
}

function asNodeSize(value: unknown): GridCanvasNodeSize | null {
  const record = asRecord(value)
  if (!record || !isPositiveFiniteNumber(record.width)) return null
  return {
    width: record.width,
    ...(isPositiveFiniteNumber(record.height) ? { height: record.height } : {}),
  }
}

function asNodeSizeMap(value: unknown): Record<string, GridCanvasNodeSize> {
  const record = asRecord(value)
  if (!record) return {}

  const sizes: Record<string, GridCanvasNodeSize> = {}
  for (const [key, size] of Object.entries(record)) {
    if (!isSafeObjectKey(key)) continue
    const parsed = asNodeSize(size)
    if (parsed) {
      sizes[key] = parsed
    }
  }
  return sizes
}

function asCustomEdge(value: unknown): GridCanvasCustomEdge | null {
  const record = asRecord(value)
  if (
    !record ||
    !isNonEmptyString(record.id) ||
    !isNonEmptyString(record.source) ||
    !isNonEmptyString(record.sourceHandle) ||
    !isNonEmptyString(record.target) ||
    !isNonEmptyString(record.targetHandle)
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
  if (isNonNegativeFiniteNumber(record.distance_meters)) {
    edge.distance_meters = record.distance_meters
  }
  if (typeof record.label === 'string') {
    edge.label = record.label
  }
  if (record.cable_type === 'overhead' || record.cable_type === 'underground' || record.cable_type === 'submarine') {
    edge.cable_type = record.cable_type
  }
  if (isNonNegativeFiniteNumber(record.voltage_level)) {
    edge.voltage_level = record.voltage_level
  }
  if (isNonNegativeFiniteNumber(record.max_capacity_kw)) {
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

function asViewport(value: unknown): { zoom: number; center: GridCanvasPosition } | undefined {
  const vp = asRecord(value)
  if (!vp) return undefined
  const center = asPosition(vp.center)
  if (!isPositiveFiniteNumber(vp.zoom) || !center) return undefined
  return { zoom: vp.zoom, center }
}

function asBuildingId(value: unknown): number | null {
  return typeof value === 'number' && Number.isSafeInteger(value) && value >= 0 ? value : null
}

function getEnvironmentMetadata(environment: EnvironmentLike | null): EnvironmentMetadata {
  const metadata = asRecord(environment?.metadata)
  return metadata ? metadata as unknown as EnvironmentMetadata : {}
}

export function extractStoredCanvasState(environment: EnvironmentLike): StoredCanvasState | null {
  const metadata = getEnvironmentMetadata(environment)
  const canvasState = asRecord(metadata.canvas_state)
  if (!canvasState) return null

  const rawNodeStates = asRecord(canvasState.nodeStates)
  return {
    hasPv: typeof canvasState.hasPv === 'boolean' ? canvasState.hasPv : false,
    hasBess: typeof canvasState.hasBess === 'boolean' ? canvasState.hasBess : false,
    hasHeatPump: typeof canvasState.hasHeatPump === 'boolean' ? canvasState.hasHeatPump : false,
    hasBoiler: typeof canvasState.hasBoiler === 'boolean' ? canvasState.hasBoiler : false,
    nodeStates: rawNodeStates ? (copySafeRecord(rawNodeStates) as Record<string, NodeState>) : {},
    nodePositions: asPositionMap(canvasState.nodePositions),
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
    isFiniteNumber(stored.layoutVersion) ? stored.layoutVersion : 0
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
      ? stored.deletedEdgeIds.filter(isNonEmptyString)
      : [],
    deletedNodeIds: canReuseStoredPositions && Array.isArray(stored.deletedNodeIds)
      ? stored.deletedNodeIds.filter(isNonEmptyString)
      : [],
    expandedBuildingId: asBuildingId(stored.expandedBuildingId),
    selectedTool: asGridCanvasTool(stored.selectedTool),
    annotations: Array.isArray(stored.annotations)
      ? stored.annotations.flatMap((item) => {
          const parsed = asAnnotation(item)
          return parsed ? [parsed] : []
        })
      : [],
    grid_scale_meters: isPositiveFiniteNumber(stored.grid_scale_meters) ? stored.grid_scale_meters : undefined,
    viewport: asViewport(stored.viewport),
  }
}

export function serializeGridCanvasState(state: GridCanvasState): GridCanvasState {
  const safeState = asRecord(state) ?? {}
  const serialized: GridCanvasState = {
    version: safeState.version === 2 ? 2 : 1,
    layoutVersion: CURRENT_GRID_CANVAS_LAYOUT_VERSION,
    buildingNodePositions: asPositionMap(safeState.buildingNodePositions),
    nodePositions: asPositionMap(safeState.nodePositions),
    nodeSizes: asNodeSizeMap(safeState.nodeSizes),
    customEdges: Array.isArray(safeState.customEdges)
      ? safeState.customEdges.flatMap((edge) => {
          const parsed = asCustomEdge(edge)
          return parsed ? [parsed] : []
        })
      : [],
    deletedEdgeIds: Array.isArray(safeState.deletedEdgeIds)
      ? safeState.deletedEdgeIds.filter(isNonEmptyString)
      : [],
    deletedNodeIds: Array.isArray(safeState.deletedNodeIds)
      ? safeState.deletedNodeIds.filter(isNonEmptyString)
      : [],
    expandedBuildingId: asBuildingId(safeState.expandedBuildingId),
    selectedTool: asGridCanvasTool(safeState.selectedTool),
    annotations: Array.isArray(safeState.annotations)
      ? safeState.annotations.flatMap((annotation) => {
          const parsed = asAnnotation(annotation)
          return parsed ? [parsed] : []
        })
      : [],
  }

  if (isPositiveFiniteNumber(safeState.grid_scale_meters)) {
    serialized.grid_scale_meters = safeState.grid_scale_meters
  }
  const viewport = asViewport(safeState.viewport)
  if (viewport !== undefined) {
    serialized.viewport = viewport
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
  const envName = typeof environment?.name === 'string' ? environment.name : ''

  return {
    name:
      typeof stored.name === 'string'
        ? stored.name
        : fallbackName ?? envName,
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
    ...copySafeRecord(row),
    id: isNonEmptyString(row.id) ? row.id : String(index + 1),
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
  if (!Array.isArray(rows)) return []
  return rows.flatMap((row) => {
    const record = asRecord(row)
    return record ? [copySafeRecord(record) as SimulationRow] : []
  })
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
      isNonEmptyString(stored.algorithm)
        ? stored.algorithm.trim()
        : 'TROEF Building Model',
    selectedKpis: Array.isArray(stored.selectedKpis)
      ? stored.selectedKpis.filter(isNonEmptyString)
      : ['SC', 'SS', 'BESS', 'FP', 'Cap', 'Cost'],
    selectedIds: Array.isArray(stored.selectedIds)
      ? stored.selectedIds.filter(isNonEmptyString)
      : [],
    jobId: isNonEmptyString(stored.jobId) ? stored.jobId : undefined,
  }
}
