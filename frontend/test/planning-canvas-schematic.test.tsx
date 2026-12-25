import React from 'react'
import { act, fireEvent, render, renderHook, screen } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { Connection, XYPosition } from '@xyflow/react'

import {
  validateSchematicConnection,
  type ConnectionEdgeLike,
  type ConnectionNodeLike,
} from '@/components/energy-system/connection-rules'
import {
  computeSchematicAutoLayout,
  getSchematicNodeDimensions,
  getSchematicNodeTier,
  type LayoutEdgeLike,
  type LayoutNodeLike,
} from '@/components/energy-system/auto-layout'
import {
  buildSchematicRunResultsFromRun,
  mapRunResultsToDiagram,
  type EdgeResultOverlay,
  type NodeResultOverlay,
  type SchematicRunResults,
} from '@/components/energy-system/diagram-results-overlay'
import type { SimulationRowRunEntry } from '@/lib/simulation-runs'
import type { EnergyFlowEdge, EnergyFlowNode, SystemConfig } from '@/components/energy-system/flow-types'
import { useCanvasHistory } from '@/app/(dashboard)/environments/[id]/hooks/use-canvas-history'
import { snapshotGridPositions } from '@/app/(dashboard)/environments/[id]/hooks/use-grid-canvas'
import { CURRENT_GRID_CANVAS_LAYOUT_VERSION, type GridCanvasState } from '@/lib/environment-metadata'
import type { Asset, Building } from '@/lib/api'

interface CapturedReactFlowProps {
  nodes: EnergyFlowNode[]
  edges: EnergyFlowEdge[]
  isValidConnection?: (connection: Connection | EnergyFlowEdge) => boolean
  onConnect?: (connection: Connection) => void
  onConnectStart?: () => void
  onInit?: (instance: {
    fitView: ReturnType<typeof vi.fn>
    getViewport: () => { x: number; y: number; zoom: number }
    screenToFlowPosition: (pos: XYPosition) => XYPosition
  }) => void
}

let capturedFlowProps: CapturedReactFlowProps | null = null
const mockFitView = vi.fn()

vi.mock('@xyflow/react', () => {
  const ReactFlowMock = (props: CapturedReactFlowProps & { children?: React.ReactNode }) => {
    capturedFlowProps = props

    React.useEffect(() => {
      props.onInit?.({
        fitView: mockFitView,
        getViewport: () => ({ x: 0, y: 0, zoom: 1 }),
        screenToFlowPosition: (pos: XYPosition) => pos,
      })
      // Only initialize once per mount like real ReactFlow
      // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [])

    return (
      <div data-testid="mock-react-flow">
        {props.nodes.map((node) => {
          const overlay = node.data?.resultOverlay as NodeResultOverlay | undefined
          return (
            <div
              key={node.id}
              data-testid={`flow-node-${node.id}`}
              data-x={node.position.x}
              data-y={node.position.y}
            >
              <span>{String(node.data?.label ?? node.id)}</span>
              {overlay && (
                <div data-testid={`node-overlay-${node.id}`}>
                  <span>{overlay.primaryLabel}</span>
                  {overlay.secondaryLabel && <span>{overlay.secondaryLabel}</span>}
                  {overlay.deltaLabel && <span>{overlay.deltaLabel}</span>}
                </div>
              )}
            </div>
          )
        })}
        {props.edges.map((edge) => {
          const overlay = edge.data?.resultOverlay as EdgeResultOverlay | undefined
          return (
            <div key={edge.id} data-testid={`flow-edge-${edge.id}`}>
              {overlay && (
                <div data-testid={`edge-overlay-${edge.id}`}>
                  <span>{overlay.formattedFlow}</span>
                  {overlay.formattedUtilization && <span>{overlay.formattedUtilization}</span>}
                </div>
              )}
            </div>
          )
        })}
        {props.children}
      </div>
    )
  }

  return {
    ReactFlow: ReactFlowMock,
    Background: () => <div data-testid="flow-background" />,
    BackgroundVariant: { Dots: 'dots' },
    Controls: () => <div data-testid="flow-controls" />,
    Handle: () => null,
    Position: { Top: 'top', Bottom: 'bottom', Left: 'left', Right: 'right' },
    MarkerType: { ArrowClosed: 'arrowclosed' },
    NodeResizer: () => null,
    BaseEdge: () => null,
    getSmoothStepPath: () => ['M 0 0 L 10 10', 5, 5],
    useInternalNode: () => undefined,
    useViewport: () => ({ x: 0, y: 0, zoom: 1 }),
    useStore: (selector: (state: { transform: [number, number, number] }) => unknown) =>
      selector({ transform: [0, 0, 1] }),
    useNodesState: <T,>(initial: T[]) => {
      const [state, setState] = React.useState<T[]>(initial)
      return [state, setState, vi.fn()] as const
    },
    useEdgesState: <T,>(initial: T[]) => {
      const [state, setState] = React.useState<T[]>(initial)
      return [state, setState, vi.fn()] as const
    },
  }
})

import { EnergySystemFlow } from '@/components/energy-system/energy-system-flow'

function makeBuilding(id: number, overrides: Partial<Building> = {}): Building {
  return {
    id,
    name: `Building ${id}`,
    building_type: 'OFFICE',
    floor_area_m2: 1200,
    num_floors: 3,
    construction_year: 2010,
    height_m: 12,
    latitude: null,
    longitude: null,
    is_energy_hub: false,
    connected_to_network: true,
    heating_demand_kwh_m2_yr: 60,
    cooling_demand_kwh_m2_yr: null,
    electricity_demand_kwh_m2_yr: 100,
    environment_id: 1,
    ...overrides,
  }
}

function makeAsset(id: number, asset_type: string, building_id: number): Asset {
  return {
    id,
    name: `${asset_type} ${id}`,
    asset_type,
    capacity_kw: 50,
    storage_kwh: asset_type === 'BATTERY' ? 100 : null,
    efficiency: 0.95,
    environment_id: 1,
    building_id,
  }
}

function makeGridCanvasState(overrides: Partial<GridCanvasState> = {}): GridCanvasState {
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
    ...overrides,
  }
}

function boxesOverlap(
  a: { x: number; y: number; width: number; height: number },
  b: { x: number; y: number; width: number; height: number },
): boolean {
  return (
    a.x < b.x + b.width &&
    a.x + a.width > b.x &&
    a.y < b.y + b.height &&
    a.y + a.height > b.y
  )
}

beforeEach(() => {
  capturedFlowProps = null
  mockFitView.mockReset()
})

// ── 1. Pure connection validation tests ──────────────────────────────────────

describe('validateSchematicConnection', () => {
  const nodes: ConnectionNodeLike[] = [
    { id: 'grid', type: 'gridNode', data: { label: 'Grid source' } },
    { id: 'mvBus', type: 'busBarNode', data: { label: 'MV bus' } },
    { id: 'heatBus', type: 'busBarNode', data: { label: 'Heat header', carrier: 'heat' } },
    { id: 'pv', type: 'pvNode', data: { label: 'Solar PV' } },
    { id: 'bess', type: 'bessNode', data: { label: 'Battery BESS' } },
    { id: 'ev', type: 'evChargerNode', data: { label: 'EV Charger' } },
    { id: 'hp', type: 'heatPumpNode', data: { label: 'Heat pump' } },
    { id: 'chp', type: 'chpNode', data: { label: 'CHP unit' } },
    { id: 'boiler', type: 'boilerNode', data: { label: 'Gas boiler' } },
    { id: 'solarThermal', type: 'solarThermalNode', data: { label: 'Solar thermal' } },
    { id: 'tes', type: 'thermalStorageNode', data: { label: 'Thermal buffer' } },
    { id: 'elecDemand1', type: 'electricityDemandNode', data: { label: 'Electricity demand 1' } },
    { id: 'elecDemand2', type: 'electricityDemandNode', data: { label: 'Electricity demand 2' } },
    { id: 'heatDemand1', type: 'heatDemandNode', data: { label: 'Heat demand 1' } },
    { id: 'heatDemand2', type: 'heatDemandNode', data: { label: 'Heat demand 2' } },
    { id: 'building-1', type: 'buildingNode', data: { label: 'Innova Office' } },
    { id: 'lec-1', type: 'lecNode', data: { label: 'Campus LEC' } },
    { id: 'zone-1', type: 'zoneBoundaryNode', data: { label: 'Industrial zone' } },
  ]

  it('accepts valid electrical, thermal, and sector-coupling connections', () => {
    expect(
      validateSchematicConnection(
        { source: 'pv', sourceHandle: 'elec-out', target: 'bess', targetHandle: 'elec-in' },
        nodes,
        [],
      ),
    ).toEqual({ valid: true, carrier: 'electricity' })

    expect(
      validateSchematicConnection(
        { source: 'grid', sourceHandle: 'elec-out', target: 'mvBus', targetHandle: 'top-center' },
        nodes,
        [],
      ),
    ).toEqual({ valid: true, carrier: 'electricity' })

    expect(
      validateSchematicConnection(
        { source: 'boiler', sourceHandle: 'heat-out', target: 'heatDemand1', targetHandle: 'heat-in' },
        nodes,
        [],
      ),
    ).toEqual({ valid: true, carrier: 'heat' })

    expect(
      validateSchematicConnection(
        { source: 'solarThermal', target: 'tes' },
        nodes,
        [],
      ),
    ).toEqual({ valid: true, carrier: 'heat' })

    // Sector-coupling nodes accept electricity on electric side and heat on thermal side
    expect(
      validateSchematicConnection(
        { source: 'pv', sourceHandle: 'elec-out', target: 'hp', targetHandle: 'elec-in' },
        nodes,
        [],
      ),
    ).toEqual({ valid: true, carrier: 'electricity' })

    expect(
      validateSchematicConnection(
        { source: 'hp', sourceHandle: 'heat-out', target: 'heatDemand1', targetHandle: 'heat-in' },
        nodes,
        [],
      ),
    ).toEqual({ valid: true, carrier: 'heat' })

    expect(
      validateSchematicConnection(
        { source: 'chp', target: 'elecDemand1' },
        nodes,
        [],
      ),
    ).toEqual({ valid: true, carrier: 'electricity' })

    expect(
      validateSchematicConnection(
        { source: 'boiler', sourceHandle: 'heat-out', target: 'building-1', targetHandle: 'left' },
        nodes,
        [],
      ),
    ).toEqual({ valid: true, carrier: 'heat' })

    expect(
      validateSchematicConnection(
        { source: 'grid', sourceHandle: 'elec-out', target: 'lec-1', targetHandle: 'elec-in' },
        nodes,
        [],
      ),
    ).toEqual({ valid: true, carrier: 'electricity' })
  })

  it('refuses self-connections with SELF_CONNECTION code', () => {
    const result = validateSchematicConnection(
      { source: 'pv', sourceHandle: 'elec-out', target: 'pv', targetHandle: 'elec-out' },
      nodes,
      [],
    )
    expect(result.valid).toBe(false)
    if (!result.valid) {
      expect(result.code).toBe('SELF_CONNECTION')
      expect(result.reason).toMatch(/itself/i)
    }
  })

  it('refuses duplicate connections in both forward and reverse directions on the same carrier', () => {
    const existingEdges: ConnectionEdgeLike[] = [
      {
        id: 'e-pv-bess',
        source: 'pv',
        sourceHandle: 'elec-out',
        target: 'bess',
        targetHandle: 'elec-in',
        data: { carrier: 'electricity' },
      },
    ]

    const forwardDup = validateSchematicConnection(
      { source: 'pv', target: 'bess' },
      nodes,
      existingEdges,
    )
    expect(forwardDup.valid).toBe(false)
    if (!forwardDup.valid) {
      expect(forwardDup.code).toBe('DUPLICATE_CONNECTION')
      expect(forwardDup.reason).toMatch(/already connected/i)
    }

    const reverseDup = validateSchematicConnection(
      { source: 'bess', target: 'pv' },
      nodes,
      existingEdges,
    )
    expect(reverseDup.valid).toBe(false)
    if (!reverseDup.valid) {
      expect(reverseDup.code).toBe('DUPLICATE_CONNECTION')
    }
  })

  it('allows a separate heat connection between multi-energy nodes already linked on electricity', () => {
    const existingEdges: ConnectionEdgeLike[] = [
      {
        id: 'e-chp-bldg-elec',
        source: 'chp',
        sourceHandle: 'elec-out',
        target: 'building-1',
        targetHandle: 'elec-in',
        data: { carrier: 'electricity' },
      },
    ]

    const heatLink = validateSchematicConnection(
      { source: 'chp', sourceHandle: 'heat-out', target: 'building-1', targetHandle: 'heat-in' },
      nodes,
      existingEdges,
    )
    expect(heatLink).toEqual({ valid: true, carrier: 'heat' })
  })

  it('infers heat carrier for generic conductor custom thermal edges, rejecting duplicate heat while allowing valid electricity on heatPump -> building-1', () => {
    const existingCustomThermalEdges: ConnectionEdgeLike[] = [
      {
        id: 'custom-hp-heat-out-building-1-left',
        source: 'hp',
        sourceHandle: 'heat-out',
        target: 'building-1',
        targetHandle: 'left',
        data: { carrier: 'conductor' },
      },
      {
        id: 'custom-boiler-bottom-building-1-top',
        source: 'boiler',
        sourceHandle: 'bottom',
        target: 'building-1',
        targetHandle: 'top',
        data: { carrier: 'conductor' },
      },
    ]

    // Duplicate thermal edge (same direction and reverse direction) must be rejected
    const duplicateThermalForward = validateSchematicConnection(
      { source: 'hp', sourceHandle: 'heat-out', target: 'building-1', targetHandle: 'top' },
      nodes,
      existingCustomThermalEdges,
    )
    expect(duplicateThermalForward.valid).toBe(false)
    if (!duplicateThermalForward.valid) {
      expect(duplicateThermalForward.code).toBe('DUPLICATE_CONNECTION')
      expect(duplicateThermalForward.reason).toMatch(/heat/i)
    }

    const duplicateThermalReverse = validateSchematicConnection(
      { source: 'building-1', sourceHandle: 'left', target: 'hp', targetHandle: 'heat-out' },
      nodes,
      existingCustomThermalEdges,
    )
    expect(duplicateThermalReverse.valid).toBe(false)
    if (!duplicateThermalReverse.valid) {
      expect(duplicateThermalReverse.code).toBe('DUPLICATE_CONNECTION')
      expect(duplicateThermalReverse.reason).toMatch(/heat/i)
    }

    // Duplicate thermal edge inferred from thermal node role (generic handles + conductor carrier)
    const duplicateBoilerThermal = validateSchematicConnection(
      { source: 'boiler', sourceHandle: 'heat-out', target: 'building-1', targetHandle: 'left' },
      nodes,
      existingCustomThermalEdges,
    )
    expect(duplicateBoilerThermal.valid).toBe(false)
    if (!duplicateBoilerThermal.valid) {
      expect(duplicateBoilerThermal.code).toBe('DUPLICATE_CONNECTION')
      expect(duplicateBoilerThermal.reason).toMatch(/heat/i)
    }

    // Valid electrical edge alongside existing custom thermal edge on heatPump -> building-1 must be allowed
    const electricalLink = validateSchematicConnection(
      { source: 'building-1', sourceHandle: 'bottom', target: 'hp', targetHandle: 'elec-in' },
      nodes,
      existingCustomThermalEdges,
    )
    expect(electricalLink).toEqual({ valid: true, carrier: 'electricity' })
  })

  it('refuses direct electrical-to-thermal connections and mismatched ports', () => {
    const pvToHeat = validateSchematicConnection(
      { source: 'pv', sourceHandle: 'elec-out', target: 'heatDemand1', targetHandle: 'heat-in' },
      nodes,
      [],
    )
    expect(pvToHeat.valid).toBe(false)
    if (!pvToHeat.valid) {
      expect(pvToHeat.code).toBe('CARRIER_MISMATCH')
      expect(pvToHeat.reason).toMatch(/sector-coupling|heat pump|electricity|heat/i)
    }

    const bessToBoiler = validateSchematicConnection(
      { source: 'bess', target: 'boiler' },
      nodes,
      [],
    )
    expect(bessToBoiler.valid).toBe(false)
    if (!bessToBoiler.valid) {
      expect(bessToBoiler.code).toBe('CARRIER_MISMATCH')
    }

    const hpHeatToElecDemand = validateSchematicConnection(
      { source: 'hp', sourceHandle: 'heat-out', target: 'elecDemand1', targetHandle: 'elec-in' },
      nodes,
      [],
    )
    expect(hpHeatToElecDemand.valid).toBe(false)
    if (!hpHeatToElecDemand.valid) {
      expect(hpHeatToElecDemand.code).toBe('CARRIER_MISMATCH')
    }

    const evToHeatBus = validateSchematicConnection(
      { source: 'ev', target: 'heatBus' },
      nodes,
      [],
    )
    expect(evToHeatBus.valid).toBe(false)
    if (!evToHeatBus.valid) {
      expect(evToHeatBus.code).toBe('CARRIER_MISMATCH')
    }
  })

  it('refuses sink-to-sink and structural container connections', () => {
    const elecSinkToSink = validateSchematicConnection(
      { source: 'elecDemand1', target: 'elecDemand2' },
      nodes,
      [],
    )
    expect(elecSinkToSink.valid).toBe(false)
    if (!elecSinkToSink.valid) {
      expect(elecSinkToSink.code).toBe('SINK_TO_SINK')
      expect(elecSinkToSink.reason).toMatch(/demand sink/i)
    }

    const heatSinkToSink = validateSchematicConnection(
      { source: 'heatDemand1', target: 'heatDemand2' },
      nodes,
      [],
    )
    expect(heatSinkToSink.valid).toBe(false)
    if (!heatSinkToSink.valid) {
      expect(heatSinkToSink.code).toBe('SINK_TO_SINK')
    }

    const zoneConnection = validateSchematicConnection(
      { source: 'zone-1', target: 'mvBus' },
      nodes,
      [],
    )
    expect(zoneConnection.valid).toBe(false)
    if (!zoneConnection.valid) {
      expect(zoneConnection.code).toBe('STRUCTURAL_NODE')
      expect(zoneConnection.reason).toMatch(/structural/i)
    }
  })
})

// ── 2. Pure automatic layout tests ───────────────────────────────────────────

describe('computeSchematicAutoLayout', () => {
  const mixedNodes: LayoutNodeLike[] = [
    { id: 'elecDemand', type: 'electricityDemandNode', position: { x: 10, y: 10 } },
    { id: 'heatDemand', type: 'heatDemandNode', position: { x: 10, y: 10 } },
    { id: 'building-1', type: 'buildingNode', position: { x: 10, y: 10 } },
    { id: 'pv', type: 'pvNode', position: { x: 10, y: 10 } },
    { id: 'bess', type: 'bessNode', position: { x: 10, y: 10 } },
    { id: 'hp', type: 'heatPumpNode', position: { x: 10, y: 10 } },
    { id: 'mvBus', type: 'busBarNode', position: { x: 10, y: 10 }, style: { width: 220 } },
    { id: 'grid', type: 'gridNode', position: { x: 10, y: 10 } },
    { id: 'tx-1', type: 'transformerNode', position: { x: 10, y: 10 } },
  ]

  const mixedEdges: LayoutEdgeLike[] = [
    { source: 'grid', target: 'mvBus' },
    { source: 'tx-1', target: 'mvBus' },
    { source: 'mvBus', target: 'pv' },
    { source: 'mvBus', target: 'bess' },
    { source: 'mvBus', target: 'hp' },
    { source: 'pv', target: 'building-1' },
    { source: 'bess', target: 'elecDemand' },
    { source: 'hp', target: 'heatDemand' },
  ]

  it('orders mixed energy topologies into deterministic left-to-right tiers with zero overlap', () => {
    const first = computeSchematicAutoLayout(mixedNodes, mixedEdges)
    const second = computeSchematicAutoLayout([...mixedNodes].reverse(), mixedEdges)

    // Determinism regardless of input ordering
    expect(first.positions).toEqual(second.positions)

    // Tier hierarchy: Tier 0 (grid/tx) < Tier 1 (bus) < Tier 2 (pv/bess/hp) < Tier 3 (building/demands)
    expect(getSchematicNodeTier('gridNode')).toBe(0)
    expect(getSchematicNodeTier('busBarNode')).toBe(1)
    expect(getSchematicNodeTier('pvNode')).toBe(2)
    expect(getSchematicNodeTier('buildingNode')).toBe(3)

    expect(first.positions.grid.x).toBeLessThan(first.positions.mvBus.x)
    expect(first.positions.mvBus.x).toBeLessThan(first.positions.pv.x)
    expect(first.positions.pv.x).toBeLessThan(first.positions['building-1'].x)
    expect(first.positions.hp.x).toBeLessThan(first.positions.heatDemand.x)

    // Provable zero bounding-box overlap for every pair of nodes
    const boxes = first.nodes.map((node) => {
      const dims = getSchematicNodeDimensions(node)
      return { id: node.id, x: node.position.x, y: node.position.y, width: dims.width, height: dims.height }
    })

    for (let i = 0; i < boxes.length; i += 1) {
      for (let j = i + 1; j < boxes.length; j += 1) {
        expect(boxesOverlap(boxes[i], boxes[j])).toBe(false)
      }
    }
  })

  it('supports top-to-bottom tier ordering without overlap', () => {
    const tb = computeSchematicAutoLayout(mixedNodes, mixedEdges, { direction: 'TB' })

    expect(tb.positions.grid.y).toBeLessThan(tb.positions.mvBus.y)
    expect(tb.positions.mvBus.y).toBeLessThan(tb.positions.pv.y)
    expect(tb.positions.pv.y).toBeLessThan(tb.positions['building-1'].y)

    const boxes = tb.nodes.map((node) => {
      const dims = getSchematicNodeDimensions(node)
      return { id: node.id, x: node.position.x, y: node.position.y, width: dims.width, height: dims.height }
    })

    for (let i = 0; i < boxes.length; i += 1) {
      for (let j = i + 1; j < boxes.length; j += 1) {
        expect(boxesOverlap(boxes[i], boxes[j])).toBe(false)
      }
    }
  })

  it('preserves relative child positions for grouped nodes and never mutates input arrays', () => {
    const groupedNodes: LayoutNodeLike[] = [
      Object.freeze({ id: 'grid', type: 'gridNode', position: Object.freeze({ x: 500, y: 500 }) }),
      Object.freeze({ id: 'lec-1', type: 'lecNode', position: Object.freeze({ x: 0, y: 0 }) }),
      Object.freeze({
        id: 'building-child',
        type: 'buildingNode',
        parentId: 'lec-1',
        position: Object.freeze({ x: 32, y: 48 }),
      }),
    ]
    const frozenInput = Object.freeze(groupedNodes)
    const frozenEdges = Object.freeze([Object.freeze({ source: 'grid', target: 'lec-1' })])

    const laidOut = computeSchematicAutoLayout(frozenInput, frozenEdges)

    // Child keeps its exact relative position inside parent
    expect(laidOut.positions['building-child']).toEqual({ x: 32, y: 48 })
    // Original objects remain unmutated
    expect(groupedNodes[0].position).toEqual({ x: 500, y: 500 })
    expect(laidOut.positions.grid).not.toEqual({ x: 500, y: 500 })
  })
})

// ── 3. Pure results overlay mapper tests ─────────────────────────────────────

describe('mapRunResultsToDiagram', () => {
  it('attaches typed node metrics and edge flows without mutating underlying site model', () => {
    const nodes: EnergyFlowNode[] = [
      Object.freeze({
        id: 'pv-1',
        type: 'pvNode',
        position: { x: 0, y: 0 },
        selected: false,
        data: Object.freeze({
          label: 'Roof PV',
          kind: 'pvNode' as const,
          enabled: true,
          capacity_kw: 61,
          efficiency: 1,
          storage_kwh: 0,
          heat_demand_kw: 0,
          elec_demand_kw: 0,
          onToggle: () => undefined,
          onSelect: () => undefined,
        }),
      }),
      Object.freeze({
        id: 'bess-1',
        type: 'bessNode',
        position: { x: 250, y: 0 },
        selected: false,
        data: Object.freeze({
          label: 'Site BESS',
          kind: 'bessNode' as const,
          enabled: true,
          capacity_kw: 60,
          efficiency: 0.95,
          storage_kwh: 100,
          heat_demand_kw: 0,
          elec_demand_kw: 0,
          onToggle: () => undefined,
          onSelect: () => undefined,
        }),
      }),
    ]

    const edges: EnergyFlowEdge[] = [
      Object.freeze({
        id: 'e-pv-bess',
        type: 'energyEdge',
        source: 'pv-1',
        sourceHandle: 'elec-out',
        target: 'bess-1',
        targetHandle: 'elec-in',
        animated: false,
        data: Object.freeze({ carrier: 'electricity', max_capacity_kw: 50 }),
      }),
    ]

    const results: SchematicRunResults = Object.freeze({
      runId: 42,
      nodeMetrics: {
        'pv-1': { powerKw: 48.2, energyKwh: 54200, baselineDeltaPct: 12.4 },
        'bess-1': { socPct: 74, selfConsumptionPct: 81 },
      },
      edgeFlows: {
        'e-pv-bess': { flowKw: 46.0, direction: 'forward' as const },
      },
    })

    const mapped = mapRunResultsToDiagram(nodes, edges, results)

    expect(mapped.hasResults).toBe(true)
    expect(mapped.summary).toEqual({ mappedNodeCount: 2, mappedEdgeCount: 1 })

    const pvOverlay = mapped.nodes[0].data.resultOverlay as NodeResultOverlay
    expect(pvOverlay.primaryLabel).toBe('48.2 kW')
    expect(pvOverlay.secondaryLabel).toBe('54.2 MWh')
    expect(pvOverlay.deltaLabel).toBe('+12.4% vs base')
    expect(pvOverlay.tone).toBe('success')

    const bessOverlay = mapped.nodes[1].data.resultOverlay as NodeResultOverlay
    expect(bessOverlay.primaryLabel).toBe('SoC 74%')
    expect(bessOverlay.secondaryLabel).toBe('SC 81%')
    expect(bessOverlay.tone).toBe('info')

    const edgeOverlay = mapped.edges[0].data.resultOverlay as EdgeResultOverlay
    expect(edgeOverlay.formattedFlow).toBe('46.0 kW')
    expect(edgeOverlay.utilizationPct).toBe(92)
    expect(edgeOverlay.formattedUtilization).toBe('92%')
    expect(edgeOverlay.tone).toBe('danger')

    // Original site model must remain completely untouched
    expect(nodes[0].data.resultOverlay).toBeUndefined()
    expect(edges[0].data.resultOverlay).toBeUndefined()

    // Clearing results strips overlays cleanly
    const cleared = mapRunResultsToDiagram(mapped.nodes, mapped.edges, null)
    expect(cleared.hasResults).toBe(false)
    expect(cleared.nodes[0].data.resultOverlay).toBeUndefined()
    expect(cleared.edges[0].data.resultOverlay).toBeUndefined()
  })

  it('computes gridSource.energyKwh from grid_import series (never kpis.Cap) and preserves export-only series', () => {
    const baseRun: SimulationRowRunEntry = {
      runId: 7,
      rowId: 'sim-1',
      status: 'COMPLETED',
      latestStatus: 'Completed',
      algorithm: 'milp',
      createdAt: '2026-01-01T00:00:00Z',
      completedAt: '2026-01-01T00:05:00Z',
      runError: null,
      kpis: {
        row_id: 'sim-1',
        SC: 0.72,
        SS: 0.55,
        BESS: 1.2,
        FP: 0.4,
        Cap: 250,
        Cost: 1200,
      },
      series: {
        demand: [20, 40, 35, 25],
        pv: [10, 25, 30, 5],
        grid_import: [12, -3, 28, Number.NaN],
        grid_export: [0, 4, 2, 0],
        battery_charge: [0, 0, 0, 0],
        battery_discharge: [0, 0, 0, 0],
        net_load: [10, 15, 5, 20],
        soc: [0.5, 0.65],
      },
      batteryResetDaily: false,
      comparable: true,
    }

    const withImport = buildSchematicRunResultsFromRun(baseRun, null, [makeBuilding(1)])
    expect(withImport).not.toBeNull()
    expect(withImport!.nodeMetrics?.gridSource).toEqual({
      powerKw: 26,
      energyKwh: 40,
    })
    expect(withImport!.nodeMetrics?.gridSource?.energyKwh).not.toBe(250)
    expect(withImport!.kpis?.gridImportKwh).toBe(40)

    // Export-only series (empty grid_import) must not be dropped and must not populate energyKwh from kpis.Cap
    const exportOnlyRun: SimulationRowRunEntry = {
      ...baseRun,
      kpis: { ...baseRun.kpis!, Cap: 500 },
      series: {
        demand: [10, 12],
        pv: [28, 54.5],
        grid_import: [],
        grid_export: [18, 42.5],
        battery_charge: [0, 0],
        battery_discharge: [0, 0],
        net_load: [-18, -42.5],
        soc: [0.8],
      },
    }

    const exportOnly = buildSchematicRunResultsFromRun(exportOnlyRun, null, [makeBuilding(1)])
    expect(exportOnly).not.toBeNull()
    expect(exportOnly!.nodeMetrics?.gridSource).toEqual({
      powerKw: 42.5,
    })
    expect(exportOnly!.nodeMetrics?.gridSource?.energyKwh).toBeUndefined()
    expect(exportOnly!.kpis?.gridImportKwh).toBeNull()
    expect(exportOnly!.edgeFlows?.['e-gridSource-mvBus']).toEqual({
      flowKw: -42.5,
      direction: 'reverse',
    })

    // Longer export series than import series preserves trailing export steps
    const unevenRun: SimulationRowRunEntry = {
      ...baseRun,
      series: {
        demand: [15, 5],
        pv: [5, 40],
        grid_import: [10],
        grid_export: [2, 35],
        battery_charge: [0, 0],
        battery_discharge: [0, 0],
        net_load: [10, -35],
        soc: [0.7],
      },
    }
    const uneven = buildSchematicRunResultsFromRun(unevenRun, null, [makeBuilding(1)])
    expect(uneven!.nodeMetrics?.gridSource).toEqual({
      powerKw: 35,
      energyKwh: 10,
    })
    expect(uneven!.edgeFlows?.['e-gridSource-mvBus']).toEqual({
      flowKw: -35,
      direction: 'reverse',
    })
  })
})

// ── 4. EnergySystemFlow interactive integration tests ────────────────────────

describe('EnergySystemFlow schematic integration', () => {
  const sampleBuildings = [
    makeBuilding(1, { name: 'Innova Office' }),
    makeBuilding(2, { name: 'Befo Factory', building_type: 'INDUSTRIAL' }),
  ]
  const sampleAssets = [
    makeAsset(1, 'SOLAR_PV', 1),
    makeAsset(2, 'BATTERY', 1),
  ]

  it('refuses invalid connections during drag and onConnect with visible status feedback, and accepts valid ones', () => {
    const onCustomEdgeCreate = vi.fn()

    render(
      <EnergySystemFlow
        buildings={sampleBuildings}
        assets={sampleAssets}
        gridCanvasState={makeGridCanvasState()}
        selectedNodeId={null}
        onNodeSelect={vi.fn()}
        onCustomEdgeCreate={onCustomEdgeCreate}
        onOpenBuilding={vi.fn()}
        onToggleBuildingExpanded={vi.fn()}
      />,
    )

    expect(capturedFlowProps?.isValidConnection).toBeDefined()

    // 1. Self-loop refused during drag
    let isSelfValid = true
    act(() => {
      isSelfValid = capturedFlowProps!.isValidConnection!({
        source: 'building-1',
        sourceHandle: 'bottom',
        target: 'building-1',
        targetHandle: 'top',
      })
    })
    expect(isSelfValid).toBe(false)
    const statusBanner = screen.getByRole('status')
    expect(statusBanner).toHaveTextContent(/connection refused/i)
    expect(statusBanner).toHaveTextContent(/itself/i)

    // 2. Duplicate backbone connection refused onConnect (gridSource -> mvBus already exists)
    act(() => {
      capturedFlowProps!.onConnect!({
        source: 'gridSource',
        sourceHandle: 'elec-out',
        target: 'mvBus',
        targetHandle: 'top-center',
      })
    })
    expect(onCustomEdgeCreate).not.toHaveBeenCalled()
    expect(screen.getByRole('status')).toHaveTextContent(/already connected/i)

    // 3. Valid connection accepted and clears refusal banner
    let isValidCustom = false
    act(() => {
      isValidCustom = capturedFlowProps!.isValidConnection!({
        source: 'mvBus',
        sourceHandle: 'bottom-center',
        target: 'building-1',
        targetHandle: 'top',
      })
    })
    expect(isValidCustom).toBe(true)
    expect(screen.queryByRole('status')).not.toBeInTheDocument()

    act(() => {
      capturedFlowProps!.onConnect!({
        source: 'mvBus',
        sourceHandle: 'bottom-center',
        target: 'building-1',
        targetHandle: 'top',
      })
    })
    expect(onCustomEdgeCreate).toHaveBeenCalledTimes(1)
    expect(onCustomEdgeCreate).toHaveBeenCalledWith(
      expect.objectContaining({
        source: 'mvBus',
        target: 'building-1',
      }),
    )
  })

  it('preserves inferred heat and electricity carriers on custom canvas edges without altering backbone conductors', () => {
    render(
      <EnergySystemFlow
        buildings={sampleBuildings}
        assets={sampleAssets}
        gridCanvasState={makeGridCanvasState({
          customEdges: [
            {
              id: 'custom-hp-heat-out-building-1-left',
              source: 'hp',
              sourceHandle: 'heat-out',
              target: 'building-1',
              targetHandle: 'left',
            },
            {
              id: 'custom-mvBus-bottom-center-building-1-top',
              source: 'mvBus',
              sourceHandle: 'bottom-center',
              target: 'building-1',
              targetHandle: 'top',
            },
          ],
        })}
        selectedNodeId={null}
        onNodeSelect={vi.fn()}
        onOpenBuilding={vi.fn()}
        onToggleBuildingExpanded={vi.fn()}
      />,
    )

    const thermalEdge = capturedFlowProps?.edges.find((e) => e.id === 'custom-hp-heat-out-building-1-left')
    const electricalEdge = capturedFlowProps?.edges.find((e) => e.id === 'custom-mvBus-bottom-center-building-1-top')
    const backboneEdge = capturedFlowProps?.edges.find((e) => e.id === 'e-gridSource-mvBus')

    expect(thermalEdge?.data.carrier).toBe('heat')
    expect(electricalEdge?.data.carrier).toBe('electricity')
    expect(backboneEdge?.data.carrier).toBe('conductor')
  })

  it('applies hierarchical auto layout and fits view when clicking Auto layout', () => {
    const onAutoLayout = vi.fn()

    render(
      <EnergySystemFlow
        buildings={sampleBuildings}
        assets={sampleAssets}
        gridCanvasState={makeGridCanvasState({
          nodePositions: {
            gridSource: { x: 400, y: 400 },
            mvBus: { x: 400, y: 400 },
            'building-1': { x: 400, y: 400 },
          },
        })}
        selectedNodeId={null}
        onNodeSelect={vi.fn()}
        onAutoLayout={onAutoLayout}
        onOpenBuilding={vi.fn()}
        onToggleBuildingExpanded={vi.fn()}
      />,
    )

    const autoLayoutButton = screen.getByRole('button', { name: /auto layout/i })
    fireEvent.click(autoLayoutButton)

    expect(onAutoLayout).toHaveBeenCalledTimes(1)
    const emittedPositions = onAutoLayout.mock.calls[0][0] as Record<string, XYPosition>

    // Grid source (Tier 0) is placed to the left of MV bus (Tier 1), which is left of Building (Tier 3)
    expect(emittedPositions.gridSource.x).toBeLessThan(emittedPositions.mvBus.x)
    expect(emittedPositions.mvBus.x).toBeLessThan(emittedPositions['building-1'].x)
    expect(mockFitView).toHaveBeenCalled()
  })

  it('disables Results overlay toggle when no simulation results exist yet', () => {
    render(
      <EnergySystemFlow
        buildings={sampleBuildings}
        assets={sampleAssets}
        gridCanvasState={makeGridCanvasState()}
        selectedNodeId={null}
        onNodeSelect={vi.fn()}
        onOpenBuilding={vi.fn()}
        onToggleBuildingExpanded={vi.fn()}
      />,
    )

    const toggleButton = screen.getByRole('button', { name: /results overlay/i })
    expect(toggleButton).toBeDisabled()
    expect(screen.queryByTestId('node-overlay-building-1')).not.toBeInTheDocument()
  })

  it('toggles node metrics and edge kW flow labels on and off without mutating site model', () => {
    const diagramResults: SchematicRunResults = {
      runId: 99,
      nodeMetrics: {
        gridSource: { powerKw: 120.5, baselineDeltaPct: -15.2 },
        'building-1': { powerKw: 42.3, selfConsumptionPct: 78, baselineDeltaPct: -11.4 },
      },
      edgeFlows: {
        'e-gridSource-mvBus': { flowKw: 120.5, utilizationPct: 84, direction: 'forward' },
        'e-tap-bldg-1': { flowKw: 42.3, utilizationPct: 52, direction: 'forward' },
      },
    }

    render(
      <EnergySystemFlow
        buildings={sampleBuildings}
        assets={sampleAssets}
        gridCanvasState={makeGridCanvasState()}
        selectedNodeId={null}
        diagramResults={diagramResults}
        onNodeSelect={vi.fn()}
        onOpenBuilding={vi.fn()}
        onToggleBuildingExpanded={vi.fn()}
      />,
    )

    const toggleButton = screen.getByRole('button', { name: /results overlay/i })
    expect(toggleButton).toBeEnabled()
    expect(toggleButton).toHaveAttribute('aria-pressed', 'false')

    // Initially hidden
    expect(screen.queryByTestId('node-overlay-building-1')).not.toBeInTheDocument()
    expect(screen.queryByTestId('edge-overlay-e-gridSource-mvBus')).not.toBeInTheDocument()

    // Toggle ON
    fireEvent.click(toggleButton)
    expect(toggleButton).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByTestId('node-overlay-gridSource')).toHaveTextContent('120.5 kW')
    expect(screen.getByTestId('node-overlay-gridSource')).toHaveTextContent('-15.2% vs base')
    expect(screen.getByTestId('node-overlay-building-1')).toHaveTextContent('42.3 kW')
    expect(screen.getByTestId('node-overlay-building-1')).toHaveTextContent('SC 78%')
    expect(screen.getByTestId('edge-overlay-e-gridSource-mvBus')).toHaveTextContent('120.5 kW')
    expect(screen.getByTestId('edge-overlay-e-gridSource-mvBus')).toHaveTextContent('84%')

    // Toggle OFF — overlays disappear and underlying node labels remain intact
    fireEvent.click(toggleButton)
    expect(toggleButton).toHaveAttribute('aria-pressed', 'false')
    expect(screen.queryByTestId('node-overlay-building-1')).not.toBeInTheDocument()
    expect(screen.queryByTestId('edge-overlay-e-gridSource-mvBus')).not.toBeInTheDocument()
    expect(screen.getByTestId('flow-node-building-1')).toHaveTextContent('Innova Office')
  })

  it('visibly restores non-empty node positions on Undo and re-applies auto-layout positions on Redo via positionSyncVersion', () => {
    const initialState = makeGridCanvasState({
      nodePositions: {
        gridSource: { x: 420, y: 310 },
        mvBus: { x: 480, y: 390 },
      },
      buildingNodePositions: {
        'building-1': { x: 550, y: 520 },
      },
    })

    let autoLayoutPositions: Record<string, XYPosition> = {}
    const onAutoLayout = vi.fn((positions: Record<string, XYPosition>) => {
      autoLayoutPositions = positions
    })

    const { rerender } = render(
      <EnergySystemFlow
        buildings={sampleBuildings}
        assets={sampleAssets}
        gridCanvasState={initialState}
        selectedNodeId={null}
        positionSyncVersion={0}
        onNodeSelect={vi.fn()}
        onAutoLayout={onAutoLayout}
        onOpenBuilding={vi.fn()}
        onToggleBuildingExpanded={vi.fn()}
      />,
    )

    // Starts at the persisted non-empty coordinates
    expect(screen.getByTestId('flow-node-gridSource')).toHaveAttribute('data-x', '420')
    expect(screen.getByTestId('flow-node-gridSource')).toHaveAttribute('data-y', '310')
    expect(screen.getByTestId('flow-node-building-1')).toHaveAttribute('data-x', '550')
    expect(screen.getByTestId('flow-node-building-1')).toHaveAttribute('data-y', '520')

    // Click Auto layout — moves nodes visually
    fireEvent.click(screen.getByRole('button', { name: /auto layout/i }))
    expect(onAutoLayout).toHaveBeenCalledTimes(1)
    expect(screen.getByTestId('flow-node-gridSource')).toHaveAttribute('data-x', String(autoLayoutPositions.gridSource.x))
    expect(screen.getByTestId('flow-node-building-1')).toHaveAttribute('data-x', String(autoLayoutPositions['building-1'].x))

    const autoLayoutState = makeGridCanvasState({
      nodePositions: autoLayoutPositions,
      buildingNodePositions: {
        '1': autoLayoutPositions['building-1'],
        '2': autoLayoutPositions['building-2'],
      },
    })

    // Simulate Undo: restore prior non-empty positions and bump positionSyncVersion -> 1
    const restoredSnapshot = snapshotGridPositions(initialState)
    const undoneState = makeGridCanvasState({
      nodePositions: restoredSnapshot,
      buildingNodePositions: {
        '1': restoredSnapshot['building-1'],
      },
    })
    rerender(
      <EnergySystemFlow
        buildings={sampleBuildings}
        assets={sampleAssets}
        gridCanvasState={undoneState}
        selectedNodeId={null}
        positionSyncVersion={1}
        onNodeSelect={vi.fn()}
        onAutoLayout={onAutoLayout}
        onOpenBuilding={vi.fn()}
        onToggleBuildingExpanded={vi.fn()}
      />,
    )

    expect(screen.getByTestId('flow-node-gridSource')).toHaveAttribute('data-x', '420')
    expect(screen.getByTestId('flow-node-gridSource')).toHaveAttribute('data-y', '310')
    expect(screen.getByTestId('flow-node-mvBus')).toHaveAttribute('data-x', '480')
    expect(screen.getByTestId('flow-node-building-1')).toHaveAttribute('data-x', '550')
    expect(screen.getByTestId('flow-node-building-1')).toHaveAttribute('data-y', '520')

    // Simulate Redo: restore auto-layout positions and bump positionSyncVersion -> 2
    rerender(
      <EnergySystemFlow
        buildings={sampleBuildings}
        assets={sampleAssets}
        gridCanvasState={autoLayoutState}
        selectedNodeId={null}
        positionSyncVersion={2}
        onNodeSelect={vi.fn()}
        onAutoLayout={onAutoLayout}
        onOpenBuilding={vi.fn()}
        onToggleBuildingExpanded={vi.fn()}
      />,
    )

    expect(screen.getByTestId('flow-node-gridSource')).toHaveAttribute('data-x', String(autoLayoutPositions.gridSource.x))
    expect(screen.getByTestId('flow-node-gridSource')).toHaveAttribute('data-y', String(autoLayoutPositions.gridSource.y))
    expect(screen.getByTestId('flow-node-building-1')).toHaveAttribute('data-x', String(autoLayoutPositions['building-1'].x))
    expect(screen.getByTestId('flow-node-building-1')).toHaveAttribute('data-y', String(autoLayoutPositions['building-1'].y))
  })
})

// ── 5. Auto-layout undo/redo history synchronization tests ───────────────────

describe('schematic auto-layout undo/redo history synchronization', () => {
  const baseConfig: SystemConfig = {
    hasPv: false,
    hasBess: false,
    hasHeatPump: false,
    hasBoiler: false,
    heat_demand_kw: 30,
    elec_demand_kw: 50,
    nodeStates: {},
    nodePositions: {},
  }

  it('snapshotGridPositions merges both buildingNodePositions and nodePositions consistently', () => {
    const merged = snapshotGridPositions({
      buildingNodePositions: {
        '1': { x: 100, y: 200 },
        'building-2': { x: 300, y: 400 },
      },
      nodePositions: {
        gridSource: { x: 10, y: 20 },
        'building-1': { x: 150, y: 250 },
      },
    })

    expect(merged).toEqual({
      'building-1': { x: 150, y: 250 },
      'building-2': { x: 300, y: 400 },
      gridSource: { x: 10, y: 20 },
    })
  })

  it('keeps grid position snapshots synchronized with useCanvasHistory across unrelated config edits', () => {
    const priorPositions: Record<string, XYPosition> = {
      gridSource: { x: 420, y: 310 },
      'building-1': { x: 550, y: 520 },
    }
    const autoLayoutPositions: Record<string, XYPosition> = {
      gridSource: { x: 0, y: 60 },
      'building-1': { x: 480, y: 40 },
    }

    const { result } = renderHook(() => useCanvasHistory(baseConfig))

    // 1. Push auto-layout step with synchronized before/after grid positions
    act(() => {
      result.current.commitConfigUpdate(
        (prev) => ({ ...prev, nodePositions: autoLayoutPositions }),
        { gridPositions: { before: priorPositions, after: autoLayoutPositions } },
      )
    })

    // 2. Push an unrelated config edit (should NOT carry a grid position snapshot)
    act(() => {
      result.current.commitConfigUpdate((prev) => ({ ...prev, hasPv: true }))
    })
    expect(result.current.config?.hasPv).toBe(true)

    // 3. First Undo reverts ONLY the unrelated config edit and returns null for grid positions
    let undoneGrid: Record<string, XYPosition> | null = {}
    act(() => {
      undoneGrid = result.current.handleUndo()
    })
    expect(undoneGrid).toBeNull()
    expect(result.current.config?.hasPv).toBe(false)

    // 4. Second Undo reverts the auto-layout entry and returns the exact prior positions
    act(() => {
      undoneGrid = result.current.handleUndo()
    })
    expect(undoneGrid).toEqual(priorPositions)

    // 5. Redo re-applies the auto-layout entry and returns the auto-layout positions
    let redoneGrid: Record<string, XYPosition> | null = null
    act(() => {
      redoneGrid = result.current.handleRedo()
    })
    expect(redoneGrid).toEqual(autoLayoutPositions)

    // 6. Undo back to prior positions, then push a new unrelated edit -> clears redo stack cleanly
    act(() => {
      result.current.handleUndo()
    })
    expect(result.current.canRedo).toBe(true)

    act(() => {
      result.current.commitConfigUpdate((prev) => ({ ...prev, hasBess: true }))
    })
    expect(result.current.canRedo).toBe(false)

    act(() => {
      redoneGrid = result.current.handleRedo()
    })
    expect(redoneGrid).toBeNull()
  })
})
