import { describe, expect, it } from 'vitest'

import {
  buildGridCanvasEdges,
  buildGridCanvasNodes,
  buildGridCanvasPositions,
  deleteGridCanvasCustomEdges,
  extractCompletedBusSizeUpdates,
  makeGridCanvasConnectionEdge,
  mergeGridCanvasNodeUpdates,
  buildGuidedEdges,
  buildGuidedLayoutPositions,
  buildNodes,
  resolveGuidedDropPosition,
  type SystemConfig,
} from '@/components/energy-system/energy-system-flow'
import type { Asset, Building } from '@/lib/api'
import { CURRENT_GRID_CANVAS_LAYOUT_VERSION, type GridCanvasState } from '@/lib/environment-metadata'
import { GRID_NODE_SIZE } from '@/components/energy-system/nodes/grid-node'
import { TRANSFORMER_NODE_WIDTH } from '@/components/energy-system/nodes/transformer-node'

function makeConfig(overrides: Partial<SystemConfig> = {}): SystemConfig {
  return {
    hasPv: false,
    hasBess: false,
    hasHeatPump: false,
    hasBoiler: false,
    heat_demand_kw: 42,
    elec_demand_kw: 24,
    nodeStates: {},
    nodePositions: {},
    ...overrides,
  }
}

function makeBuilding(id: number, overrides: Partial<Building> = {}): Building {
  return {
    id,
    name: `Building ${id}`,
    building_type: 'OFFICE',
    floor_area_m2: 1000,
    num_floors: 2,
    construction_year: 2000,
    height_m: 8,
    latitude: null,
    longitude: null,
    is_energy_hub: false,
    connected_to_network: true,
    heating_demand_kwh_m2_yr: 80,
    cooling_demand_kwh_m2_yr: null,
    electricity_demand_kwh_m2_yr: 120,
    environment_id: 1,
    ...overrides,
  }
}

function makeAsset(id: number, asset_type: string, building_id: number | null, overrides: Partial<Asset> = {}): Asset {
  return {
    id,
    name: `${asset_type} ${id}`,
    asset_type,
    capacity_kw: 25,
    storage_kwh: null,
    efficiency: null,
    environment_id: 1,
    building_id,
    ...overrides,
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

describe('energy-system guided layout', () => {
  it('keeps heat and electricity demand in separate lanes', () => {
    const positions = buildGuidedLayoutPositions(makeConfig())

    expect(positions.heatDemand.y).toBeLessThan(positions.elecDemand.y)
    expect(Math.abs(positions.elecDemand.y - positions.heatDemand.y)).toBeGreaterThanOrEqual(140)
  })

  it('creates the managed heat path when heat assets are enabled', () => {
    const edges = buildGuidedEdges(makeConfig({ hasHeatPump: true }))

    expect(edges.map((edge) => edge.id)).toContain('e-line-hp')
    expect(edges.map((edge) => edge.id)).toContain('e-hp-demand')
    expect(edges.map((edge) => edge.id)).toContain('e-hpHeatTap-heatDemand')
  })

  it('snaps dropped assets into guided slots instead of arbitrary overlap-prone positions', () => {
    const positions = buildGuidedLayoutPositions(makeConfig({ hasPv: true, hasBess: true }))
    const nextHeatPumpPosition = resolveGuidedDropPosition('heatPump', positions)

    expect(nextHeatPumpPosition.x).toBeGreaterThan(positions.bess.x)
    expect(nextHeatPumpPosition.y).toBeLessThan(positions.elecDemand.y)
  })

  it('builds LEC nodes and grid edges from environment LECs', () => {
    const config = makeConfig({
      nodePositions: {
        'lec-7': { x: 420, y: 340 },
      },
    })
    const lecs = [
      {
        id: 7,
        name: 'Community A',
        building_ids: [1, 2],
      },
    ]

    const nodes = buildNodes(config, null, () => {}, () => {}, null, lecs)
    const edges = buildGuidedEdges(config, lecs)

    expect(nodes).toEqual(
      expect.arrayContaining([
        expect.objectContaining({
          id: 'lec-7',
          type: 'lecNode',
          position: { x: 420, y: 340 },
          data: expect.objectContaining({
            label: 'Community A',
            lecId: 7,
            buildingCount: 2,
          }),
        }),
      ]),
    )
    expect(edges.map((edge) => edge.id)).toContain('e-grid-lec-7')
  })
})

describe('universal grid canvas layout', () => {
  it('keeps the empty canvas simple without empty zone equipment', () => {
    const positions = buildGridCanvasPositions([], makeGridCanvasState())

    expect(positions.gridSource.y).toBeLessThan(positions.mvBus.y)
    expect(positions.gridSource.x).toBe(260 - GRID_NODE_SIZE / 2)
    expect(Object.keys(positions)).toEqual(['gridSource', 'mvBus'])
    expect(buildGridCanvasEdges([]).map((edge) => edge.id)).toEqual(['e-gridSource-mvBus'])
  })

  it('places each building in populated zones without overlapping generated positions', () => {
    const buildings = [makeBuilding(1), makeBuilding(2), makeBuilding(3)]
    const positions = buildGridCanvasPositions(
      buildings,
      makeGridCanvasState(),
    )
    const edges = buildGridCanvasEdges(buildings)
    const transformerOneEdge = edges.find((edge) => edge.target === 'transformer-1')

    expect(positions['building-1'].y).toBeGreaterThan(positions.mvBus.y)
    expect(positions['transformer-1'].x).toBe(positions['building-1'].x + 40 - TRANSFORMER_NODE_WIDTH / 2)
    expect(transformerOneEdge?.targetHandle).toBe('top')
    expect(new Set([
      `${positions['building-1'].x}:${positions['building-1'].y}`,
      `${positions['building-2'].x}:${positions['building-2'].y}`,
      `${positions['building-3'].x}:${positions['building-3'].y}`,
    ])).toHaveLength(3)
  })

  it('uses persisted building positions when available', () => {
    const positions = buildGridCanvasPositions(
      [makeBuilding(12)],
      makeGridCanvasState({
        buildingNodePositions: {
          '12': { x: 900, y: 420 },
        },
      }),
    )

    expect(positions['building-12']).toEqual({ x: 900, y: 420 })
  })

  it('uses persisted equipment positions for movable grid canvas nodes', () => {
    const positions = buildGridCanvasPositions(
      [makeBuilding(12, { building_type: 'OFFICE' })],
      makeGridCanvasState({
        nodePositions: {
          gridSource: { x: 80, y: 40 },
          mvBus: { x: 120, y: 160 },
          'transformer-1': { x: 220, y: 260 },
          'lvBus-1': { x: 320, y: 360 },
        },
      }),
    )

    expect(positions.gridSource).toEqual({ x: 80, y: 40 })
    expect(positions.mvBus).toEqual({ x: 120, y: 160 })
    expect(positions['transformer-1']).toEqual({ x: 220, y: 260 })
    expect(positions['lvBus-1']).toEqual({ x: 320, y: 360 })
  })

  it('keeps transformer position generated when a building has a saved drag position', () => {
    const generated = buildGridCanvasPositions([makeBuilding(12, { building_type: 'OFFICE' })], makeGridCanvasState())
    const dragged = buildGridCanvasPositions(
      [makeBuilding(12, { building_type: 'OFFICE' })],
      makeGridCanvasState({
        buildingNodePositions: {
          '12': { x: 900, y: 420 },
        },
      }),
    )

    expect(dragged['building-12']).toEqual({ x: 900, y: 420 })
    expect(dragged['transformer-1']).toEqual(generated['transformer-1'])
  })

  it('connects grid source through transformer and feeder to every building', () => {
    const edges = buildGridCanvasEdges([makeBuilding(1), makeBuilding(2)])

    expect(edges.map((edge) => `${edge.source}->${edge.target}`)).toContain('gridSource->mvBus')
    expect(edges.map((edge) => `${edge.source}->${edge.target}`)).toContain('mvBus->transformer-1')
    expect(edges.map((edge) => `${edge.source}->${edge.target}`)).toContain('transformer-1->lvBus-1')
    expect(edges.map((edge) => `${edge.source}->${edge.target}`)).toContain('lvBus-1->tap-1')
    expect(edges.map((edge) => `${edge.source}->${edge.target}`)).toContain('tap-1->building-1')
    expect(edges.map((edge) => `${edge.source}->${edge.target}`)).toContain('lvBus-1->tap-2')
    expect(edges.map((edge) => `${edge.source}->${edge.target}`)).toContain('tap-2->building-2')
  })

  it('builds grid backbone and building nodes from environment data', () => {
    const nodes = buildGridCanvasNodes({
      buildings: [makeBuilding(1, { name: 'Library' })],
      assets: [makeAsset(1, 'SOLAR_PV', 1), makeAsset(2, 'BATTERY', 1, { storage_kwh: 40 })],
      gridCanvasState: makeGridCanvasState(),
      selectedNodeId: null,
      onOpenBuilding: () => undefined,
      onToggleBuildingExpanded: () => undefined,
    })

    expect(nodes.map((node) => node.id)).toContain('gridSource')
    expect(nodes.map((node) => node.id)).toContain('mvBus')
    expect(nodes.map((node) => node.id)).toContain('transformer-1')
    expect(nodes.map((node) => node.id)).toContain('lvBus-1')
    expect(nodes.map((node) => node.id)).toContain('tap-1')
    expect(nodes.map((node) => node.id)).toContain('building-1')
    expect(nodes.find((node) => node.id === 'building-1')?.data).toMatchObject({
      label: 'Library',
      kind: 'buildingNode',
      buildingId: 1,
      assetBadges: ['PV', 'BESS'],
    })
  })

  it('marks only the expanded building as expanded', () => {
    const nodes = buildGridCanvasNodes({
      buildings: [makeBuilding(1), makeBuilding(2)],
      assets: [],
      gridCanvasState: makeGridCanvasState({ expandedBuildingId: 2 }),
      selectedNodeId: 'building-2',
      onOpenBuilding: () => undefined,
      onToggleBuildingExpanded: () => undefined,
    })

    expect(nodes.find((node) => node.id === 'building-1')?.data.expanded).toBe(false)
    expect(nodes.find((node) => node.id === 'building-2')?.data.expanded).toBe(true)
    expect(nodes.find((node) => node.id === 'building-2')?.selected).toBe(true)
  })

  it('uses the same fixed bus bar handles for MV and LV bus bars', () => {
    const buildings = [1, 2, 3, 4].map((id) => makeBuilding(id, { building_type: 'OFFICE' }))
    const nodes = buildGridCanvasNodes({
      buildings,
      assets: [],
      gridCanvasState: makeGridCanvasState(),
      selectedNodeId: null,
      onOpenBuilding: () => undefined,
      onToggleBuildingExpanded: () => undefined,
    })
    const edges = buildGridCanvasEdges(buildings)

    expect(nodes.find((node) => node.id === 'mvBus')?.data.bottomHandles).toBeUndefined()
    expect(nodes.find((node) => node.id === 'lvBus-1')?.data.bottomHandles).toBeUndefined()
    expect(edges.filter((edge) => edge.source === 'lvBus-1').map((edge) => edge.sourceHandle)).toEqual([
      'bottom-left',
      'bottom-center',
      'bottom-right',
      'bottom-right',
    ])
  })

  it('appends custom handle-to-handle canvas edges after generated topology edges', () => {
    const customEdges = [
      {
        id: 'custom-gridSource-elec-out-lvBus-1-top-right',
        source: 'gridSource',
        sourceHandle: 'elec-out',
        target: 'lvBus-1',
        targetHandle: 'top-right',
      },
    ]
    const edges = buildGridCanvasEdges([makeBuilding(1, { building_type: 'OFFICE' })], customEdges)

    expect(edges.at(-1)).toMatchObject({
      id: 'custom-gridSource-elec-out-lvBus-1-top-right',
      source: 'gridSource',
      sourceHandle: 'elec-out',
      target: 'lvBus-1',
      targetHandle: 'top-right',
      type: 'energyEdge',
      deletable: true,
      selectable: true,
      interactionWidth: 28,
    })
    expect(edges.find((edge) => edge.id === 'e-gridSource-mvBus')?.deletable).toBe(true)
    expect(edges.find((edge) => edge.id === 'e-gridSource-mvBus')?.selectable).toBe(true)
  })

  it('creates a persisted edge from a completed React Flow connection', () => {
    const edge = makeGridCanvasConnectionEdge({
      source: 'mvBus',
      sourceHandle: 'bottom-center',
      target: 'transformer-1',
      targetHandle: 'top',
    })

    expect(edge).toEqual({
      id: 'custom-mvBus-bottom-center-transformer-1-top',
      source: 'mvBus',
      sourceHandle: 'bottom-center',
      target: 'transformer-1',
      targetHandle: 'top',
    })
  })

  it('removes only deleted custom edges from persisted canvas state', () => {
    const customEdges = [
      {
        id: 'custom-mvBus-bottom-center-transformer-1-top',
        source: 'mvBus',
        sourceHandle: 'bottom-center',
        target: 'transformer-1',
        targetHandle: 'top',
      },
      {
        id: 'custom-gridSource-elec-out-lvBus-1-top-right',
        source: 'gridSource',
        sourceHandle: 'elec-out',
        target: 'lvBus-1',
        targetHandle: 'top-right',
      },
    ]

    expect(deleteGridCanvasCustomEdges(customEdges, ['custom-mvBus-bottom-center-transformer-1-top', 'e-gridSource-mvBus'])).toEqual([
      {
        id: 'custom-gridSource-elec-out-lvBus-1-top-right',
        source: 'gridSource',
        sourceHandle: 'elec-out',
        target: 'lvBus-1',
        targetHandle: 'top-right',
      },
    ])
  })

  it('uses persisted bus bar widths from grid canvas state', () => {
    const nodes = buildGridCanvasNodes({
      buildings: [makeBuilding(1, { building_type: 'OFFICE' })],
      assets: [],
      gridCanvasState: makeGridCanvasState({
        nodeSizes: {
          mvBus: { width: 900 },
          'lvBus-1': { width: 420 },
        },
      }),
      selectedNodeId: null,
      onOpenBuilding: () => undefined,
      onToggleBuildingExpanded: () => undefined,
    })

    expect(nodes.find((node) => node.id === 'mvBus')?.style?.width).toBe(900)
    expect(nodes.find((node) => node.id === 'lvBus-1')?.style?.width).toBe(420)
  })

  it('makes grid source, transformers, bus bars, and buildings draggable', () => {
    const nodes = buildGridCanvasNodes({
      buildings: [makeBuilding(1, { building_type: 'OFFICE' })],
      assets: [],
      gridCanvasState: makeGridCanvasState(),
      selectedNodeId: null,
      onOpenBuilding: () => undefined,
      onToggleBuildingExpanded: () => undefined,
    })

    expect(nodes.find((node) => node.id === 'gridSource')?.draggable).toBe(true)
    expect(nodes.find((node) => node.id === 'mvBus')?.draggable).toBe(true)
    expect(nodes.find((node) => node.id === 'transformer-1')?.draggable).toBe(true)
    expect(nodes.find((node) => node.id === 'lvBus-1')?.draggable).toBe(true)
    expect(nodes.find((node) => node.id === 'building-1')?.draggable).not.toBe(false)
  })

  it('extracts completed React Flow bus bar resize changes for persistence', () => {
    const sizes = extractCompletedBusSizeUpdates([
      {
        id: 'mvBus',
        type: 'dimensions',
        dimensions: { width: 900, height: 6 },
        resizing: false,
        setAttributes: true,
      },
      {
        id: 'lvBus-1',
        type: 'dimensions',
        dimensions: { width: 420, height: 6 },
        resizing: true,
        setAttributes: true,
      },
      {
        id: 'building-1',
        type: 'dimensions',
        dimensions: { width: 202, height: 120 },
        resizing: false,
        setAttributes: true,
      },
    ])

    expect(sizes).toEqual({ mvBus: { width: 900, height: 6 } })
  })

  it('preserves an actively dragged building position when generated nodes are refreshed', () => {
    const initialNodes = buildGridCanvasNodes({
      buildings: [makeBuilding(1, { name: 'Library' })],
      assets: [],
      gridCanvasState: makeGridCanvasState(),
      selectedNodeId: null,
      onOpenBuilding: () => undefined,
      onToggleBuildingExpanded: () => undefined,
    })
    const refreshedNodes = buildGridCanvasNodes({
      buildings: [makeBuilding(1, { name: 'Library' })],
      assets: [makeAsset(1, 'SOLAR_PV', 1)],
      gridCanvasState: makeGridCanvasState(),
      selectedNodeId: null,
      onOpenBuilding: () => undefined,
      onToggleBuildingExpanded: () => undefined,
    })
    const draggedNodes = initialNodes.map((node) =>
      node.id === 'building-1'
        ? { ...node, dragging: true, position: { x: 444, y: 555 } }
        : node,
    )

    const merged = mergeGridCanvasNodeUpdates(draggedNodes, refreshedNodes)

    expect(merged.find((node) => node.id === 'building-1')?.position).toEqual({ x: 444, y: 555 })
    expect(merged.find((node) => node.id === 'building-1')?.data.assetBadges).toEqual(['PV'])
  })
})
