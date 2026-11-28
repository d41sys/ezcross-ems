import type { NodeState, EnergyNodeData } from './types'
import type { XYPosition, MarkerType } from '@xyflow/react'
import type React from 'react'

export interface SystemConfig {
  hasPv: boolean
  hasBess: boolean
  hasHeatPump: boolean
  hasBoiler: boolean
  heat_demand_kw: number
  elec_demand_kw: number
  nodeStates: Record<string, NodeState>
  nodePositions?: Record<string, XYPosition>
}

export interface PlannerLiveSnapshot {
  hasCompletedRun: boolean
  pvGenerationKw: number | null
  batterySocPct: number | null
  buildingDemandKw: number | null
}

export type GuidedMovableNodeId = 'pv' | 'bess' | 'heatPump' | 'boiler'

export interface FlowLec {
  id: number
  name: string
  building_ids?: number[]
  transformer_capacity_kw?: number
}

export interface EnergyFlowNode {
  id: string
  type: string
  position: XYPosition
  selected: boolean
  data: EnergyNodeData
  dragging?: boolean
  selectable?: boolean
  deletable?: boolean
  draggable?: boolean
  zIndex?: number
  style?: React.CSSProperties
  measured?: { width: number; height: number }
}

export interface EnergyFlowEdge {
  id: string
  type: string
  source: string
  sourceHandle: string
  target: string
  targetHandle: string
  animated: boolean
  markerEnd?: { type: MarkerType; color: string; width: number; height: number }
  markerStart?: { type: MarkerType; color: string; width: number; height: number }
  deletable?: boolean
  selectable?: boolean
  interactionWidth?: number
  data: Record<string, unknown>
}
