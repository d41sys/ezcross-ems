import type React from 'react'
import {
  MarkerType,
  type NodeTypes,
  type EdgeTypes,
  type XYPosition,
} from '@xyflow/react'

import { JunctionNode } from './nodes/junction-node'
import { BoilerNode } from './nodes/boiler-node'
import { BessNode } from './nodes/bess-node'
import { BuildingNode } from './nodes/building-node'
import { TapNode, TAP_NODE_W } from './nodes/tap-node'
import { ElectricityDemandNode } from './nodes/electricity-demand-node'
import { FeederNode } from './nodes/feeder-node'
import { GridNode, GRID_NODE_SIZE } from './nodes/grid-node'
import { HeatDemandNode } from './nodes/heat-demand-node'
import { HeatPumpNode } from './nodes/heat-pump-node'
import { PvNode } from './nodes/pv-node'
import { BusBarNode } from './nodes/bus-bar-node'
import { LecNode } from './nodes/lec-node'
import { TransformerNode, TRANSFORMER_NODE_WIDTH } from './nodes/transformer-node'
import { ZoneBoundaryNode } from './nodes/zone-boundary-node'
import { EnergyEdge } from './edges/energy-edge'

export const NODE_TYPES: NodeTypes = {
  junctionNode: JunctionNode,
  gridNode: GridNode,
  busBarNode: BusBarNode,
  transformerNode: TransformerNode,
  zoneBoundaryNode: ZoneBoundaryNode,
  feederNode: FeederNode,
  buildingNode: BuildingNode,
  tapNode: TapNode,
  pvNode: PvNode,
  bessNode: BessNode,
  heatPumpNode: HeatPumpNode,
  boilerNode: BoilerNode,
  electricityDemandNode: ElectricityDemandNode,
  heatDemandNode: HeatDemandNode,
  lecNode: LecNode,
}

export const EDGE_TYPES: EdgeTypes = {
  energyEdge: EnergyEdge,
}

export const DEFAULT_EDGE_OPTIONS = { type: 'energyEdge' }

export const FLOW_COLORS = {
  electricity: 'var(--success-solid)',
  heat: 'var(--danger-solid)',
  canvas: 'var(--surface-canvas)',
  grid: 'var(--border-subtle)',
  controlsBackground: 'var(--surface-bg)',
} as const

export const FIT_VIEW_OPTIONS  = { padding: 0.42 }
export const FLOW_CANVAS_STYLE = { background: FLOW_COLORS.canvas }
export const BACKGROUND_STYLE  = { opacity: 1 }

/** Distinct token colours for energy communities: the diagram's highlights and the map's buildings. */
export const LEC_HIGHLIGHT_COLORS = [
  'var(--status-red)',
  'var(--status-yellow)',
  'var(--status-green)',
  'var(--status-cyan)',
  'var(--status-blue)',
  'var(--status-magenta)',
] as const
// A flat control: a border and no shadow.
export const CONTROLS_STYLE: React.CSSProperties = {
  border: '1px solid var(--border-default)',
  borderRadius: 'var(--radius-md)',
  background: FLOW_COLORS.controlsBackground,
  overflow: 'hidden',
  boxShadow: 'none',
  // the same corner offset as the map view's zoom stack, so it does not jump on a view switch
  margin: 10,
  // React Flow paints its buttons from these; without them they stay white in the dark theme.
  '--xy-controls-button-background-color': 'var(--surface-bg)',
  '--xy-controls-button-background-color-hover': 'var(--interactive-ghost-hover)',
  '--xy-controls-button-color': 'var(--text-default)',
  '--xy-controls-button-color-hover': 'var(--text-default)',
  '--xy-controls-button-border-color': 'var(--border-subtle)',
} as React.CSSProperties

// Sentence case, the same names as the map and network views' zoom stacks.
export const CONTROLS_LABELS = {
  'controls.zoomIn.ariaLabel': 'Zoom in',
  'controls.zoomOut.ariaLabel': 'Zoom out',
  'controls.fitView.ariaLabel': 'Fit view',
}

function arrowMarker(color: string) {
  return { type: MarkerType.ArrowClosed, color, width: 14, height: 14 }
}

export function elecEdge(id: string, source: string, sh: string, target: string, th: string, label?: string, bidir = false) {
  return {
    id,
    type: 'energyEdge',
    source,
    sourceHandle: sh,
    target,
    targetHandle: th,
    animated: true,
    markerEnd: arrowMarker(FLOW_COLORS.electricity),
    ...(bidir ? { markerStart: arrowMarker(FLOW_COLORS.electricity) } : {}),
    data: { carrier: 'electricity', label } as Record<string, unknown>,
  }
}

export function heatEdge(id: string, source: string, sh: string, target: string, th: string, label?: string) {
  return {
    id,
    type: 'energyEdge',
    source,
    sourceHandle: sh,
    target,
    targetHandle: th,
    animated: true,
    markerEnd: arrowMarker(FLOW_COLORS.heat),
    data: { carrier: 'heat', label } as Record<string, unknown>,
  }
}

export function conductorEdge(id: string, source: string, sh: string, target: string, th: string, bidir = false, markerEndOnly = false, markerStartOnly = false) {
  return {
    id,
    type: 'energyEdge',
    source,
    sourceHandle: sh,
    target,
    targetHandle: th,
    animated: false,
    markerEnd: (bidir || markerEndOnly) ? arrowMarker(FLOW_COLORS.electricity) : undefined,
    markerStart: (bidir || markerStartOnly) ? arrowMarker(FLOW_COLORS.electricity) : undefined,
    deletable: true,
    selectable: true,
    interactionWidth: 20,
    data: { carrier: 'conductor' } as Record<string, unknown>,
  }
}

export function heatConductorEdge(id: string, source: string, sh: string, target: string, th: string) {
  return {
    id,
    type: 'energyEdge',
    source,
    sourceHandle: sh,
    target,
    targetHandle: th,
    animated: false,
    markerEnd: undefined,
    deletable: true,
    selectable: true,
    interactionWidth: 20,
    data: { carrier: 'heat-conductor' } as Record<string, unknown>,
  }
}

export { TAP_NODE_W }

// Layout constants for grid canvas
export const BLDG_SPACING = 120
export const BLDG_WIDTH = 80
export const ZONE_PADDING = 60
export const ZONE_GAP = 100
export const TX_WIDTH = TRANSFORMER_NODE_WIDTH
export const GRID_SRC_W = GRID_NODE_SIZE
export const GRID_SRC_Y = 0
export const MV_BUS_Y = 110
export const TX_Y = 220
export const LV_TAP_Y = 380
export const TAP_Y = LV_TAP_Y + 16
export const BLDG_Y = 530

export const ZONE_DEFS = [
  {
    id: 'residential' as const,
    label: 'Residential',
    keywords: ['resid', 'house', 'apart', 'home', 'dwell', 'flat'],
    bgColor: 'color-mix(in srgb, var(--warning-solid) 10%, transparent)',
    borderColor: 'color-mix(in srgb, var(--warning-solid) 55%, transparent)',
    labelColor: 'var(--warning-foreground)',
  },
  {
    id: 'industrial' as const,
    label: 'Industrial',
    keywords: ['indust', 'office', 'warehou', 'factor', 'logistic', 'manufactur'],
    bgColor: 'color-mix(in srgb, var(--status-blue) 10%, transparent)',
    borderColor: 'color-mix(in srgb, var(--status-blue) 55%, transparent)',
    labelColor: 'var(--info-foreground)',
  },
  {
    id: 'commercial' as const,
    label: 'Commercial',
    keywords: ['commer', 'retail', 'shop', 'store', 'hotel', 'restaur'],
    bgColor: 'color-mix(in srgb, var(--success-solid) 10%, transparent)',
    borderColor: 'color-mix(in srgb, var(--success-solid) 55%, transparent)',
    labelColor: 'var(--success-foreground)',
  },
]

export const ZONE_HANDLE = ['bottom-left', 'bottom-center', 'bottom-right'] as const
export const BUS_BOTTOM_HANDLES = ['bottom-left', 'bottom-center', 'bottom-right'] as const

export const GUIDED_BASE_POSITIONS: Record<string, XYPosition> = {
  grid: { x: 110, y: 280 },
  bessTap: { x: 388, y: 318 },
  pvTap: { x: 610, y: 318 },
  hpTap: { x: 900, y: 318 },
  boilerHeatTap: { x: 760, y: 128 },
  hpHeatTap: { x: 980, y: 128 },
  pv: { x: 520, y: 110 },
  bess: { x: 420, y: 458 },
  heatPump: { x: 750, y: 180 },
  boiler: { x: 520, y: 24 },
  elecDemand: { x: 1120, y: 280 },
  heatDemand: { x: 1120, y: 90 },
}
