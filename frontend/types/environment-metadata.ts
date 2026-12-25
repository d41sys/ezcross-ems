import type { NodeState } from '@/components/energy-system/types'

export interface SimulationDraft {
  description: string
  year: string
  isThermal: string
  retrofitPackage: string
  retrofitParameters: string
  pvFactor: string
  batteryCapacity: string
  batteryScale: string
  batteryCycle: string
  batteryUse: string
  batteryRate: string
  socMin: string
  socMax: string
  socLast: string
  powerContract: string
  chargeEff: string
  dischargeEff: string
  status: string
  batteryRamp?: string
  socInit?: string
  weatherStation?: string
}

export interface RunSimulationConfig {
  algorithm: string
  selectedKpis: string[]
}

export interface SimulationRow {
  [key: string]: unknown
  id: string
  description: string
  year: string
  isThermal: string
  retrofitPackage: string
  retrofitParameters: string
  pvFactor: string
  batteryCapacity: string
  batteryScale: string
  batteryCycle: string
  batteryUse: string
  batteryRate: string
  socMin: string
  socMax: string
  socLast: string
  powerContract: string
  chargeEff: string
  dischargeEff: string
  status: string
}

interface StoredUpload {
  fileName: string
  filePath?: string
  uploadedAt?: string
}

export interface BuildingInfoState {
  name: string
  groupBuildingId: string
  address: string
  useThermalDemand: boolean
  parameterFileName: string
  parameterFilePath?: string
  weatherAddress: string
  retrofitPackage: string
  retrofitParameters: string
}

export interface StoredCanvasState {
  hasPv: boolean
  hasBess: boolean
  hasHeatPump: boolean
  hasBoiler: boolean
  nodeStates: Record<string, NodeState>
  nodePositions?: Record<string, { x: number; y: number }>
}

export type GridCanvasTool = 'select' | 'text' | 'shape' | 'arrow'

export interface GridCanvasPosition {
  x: number
  y: number
}

export interface GridCanvasNodeSize {
  width: number
  height?: number
}

export interface GridCanvasCustomEdge {
  id: string
  source: string
  sourceHandle: string
  target: string
  targetHandle: string
  distance_meters?: number
  label?: string
  cable_type?: 'overhead' | 'underground' | 'submarine'
  voltage_level?: number
  max_capacity_kw?: number
  waypoints?: GridCanvasPosition[]
}

export type GridCanvasAnnotation =
  | {
      id: string
      type: 'text'
      position: GridCanvasPosition
      text: string
    }
  | {
      id: string
      type: 'highlight'
      position: GridCanvasPosition
      size: { width: number; height: number }
      label?: string
    }
  | {
      id: string
      type: 'arrow'
      source: string
      target: string
      label?: string
    }

export interface GridCanvasState {
  version: 1 | 2
  layoutVersion: number
  buildingNodePositions: Record<string, GridCanvasPosition>
  nodePositions: Record<string, GridCanvasPosition>
  nodeSizes: Record<string, GridCanvasNodeSize>
  customEdges: GridCanvasCustomEdge[]
  deletedEdgeIds: string[]
  deletedNodeIds: string[]
  expandedBuildingId: number | null
  selectedTool: GridCanvasTool
  annotations: GridCanvasAnnotation[]
  grid_scale_meters?: number
  dismissed_suggestions?: string[]
  viewport?: {
    zoom: number
    center: GridCanvasPosition
  }
}

interface StoredTroefResultSummary {
  status: string
  kpis?: Record<string, number>
  charts?: Record<string, unknown>
  updatedAt?: string
}

export interface StoredVisualizationRunState extends RunSimulationConfig {
  selectedIds?: string[]
  jobId?: string
}

export interface SpatialTemplate {
  id: string
  name: string
  category: 'building' | 'layout'
  created_at: string
  buildings: Array<{
    building_type: string
    relative_position: GridCanvasPosition
    assets: Array<{ asset_type: string; capacity_kw: number; storage_kwh?: number }>
  }>
  connections: Array<{ source_index: number; target_index: number }>
}

export interface EnvironmentMetadata {
  building_info?: BuildingInfoState
  canvas_state?: StoredCanvasState
  grid_canvas_state?: GridCanvasState
  saved_templates?: SpatialTemplate[]
  asset_files?: {
    electricity_demand_csv?: StoredUpload
    pv_generation_csv?: StoredUpload
    building_parameter_csv?: StoredUpload
  }
  /** Files stored on the server for this environment; written by the backend on upload. */
  uploaded_files?: Array<StoredUpload & { category: string }>
  simulation_rows?: SimulationRow[]
  visualization_run?: StoredVisualizationRunState
  troef_results?: {
    bySimulationId: Record<string, StoredTroefResultSummary>
  }
}
