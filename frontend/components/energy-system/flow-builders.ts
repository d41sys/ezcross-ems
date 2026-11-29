import type React from 'react'
import type { Connection, NodeChange, XYPosition } from '@xyflow/react'
import type { Asset, Building } from '@/lib/api'
import type { GridCanvasCustomEdge, GridCanvasNodeSize, GridCanvasState } from '@/lib/environment-metadata'
import { calculateEdgeDistance } from '@/lib/spatial-utils'
import type { EnergyNodeData, NodeState } from './types'
import type { EnergyFlowNode, FlowLec, GuidedMovableNodeId, PlannerLiveSnapshot, SystemConfig } from './flow-types'
import {
  BLDG_SPACING,
  BLDG_WIDTH,
  BLDG_Y,
  BUS_BOTTOM_HANDLES,
  conductorEdge,
  elecEdge,
  GRID_SRC_W,
  GRID_SRC_Y,
  GUIDED_BASE_POSITIONS,
  heatConductorEdge,
  heatEdge,
  LV_TAP_Y,
  MV_BUS_Y,
  TAP_NODE_W,
  TAP_Y,
  TX_WIDTH,
  TX_Y,
  ZONE_DEFS,
  ZONE_GAP,
  ZONE_HANDLE,
  ZONE_PADDING,
} from './flow-constants'

const HOURS_PER_YEAR = 8760

interface ZoneLayout {
  zoneIdx: number
  buildings: Building[]
  x: number
  width: number
  centerX: number
}

function zoneContentWidth(n: number): number {
  return n <= 1 ? BLDG_WIDTH : (n - 1) * BLDG_SPACING + BLDG_WIDTH
}

function zoneTotalWidth(n: number): number {
  return zoneContentWidth(n) + 2 * ZONE_PADDING
}

function assignZoneIdx(building: Building): number {
  const bt = (building.building_type ?? '').toLowerCase()
  for (let i = 0; i < ZONE_DEFS.length; i++) {
    if (ZONE_DEFS[i].keywords.some((kw) => bt.includes(kw))) return i
  }
  return building.id % ZONE_DEFS.length
}

function computeZoneLayouts(buildings: Building[]): { zones: ZoneLayout[]; totalWidth: number } {
  const groups: Building[][] = [[], [], []]
  for (const b of buildings) groups[assignZoneIdx(b)].push(b)

  let curX = 0
  const zones: ZoneLayout[] = ZONE_DEFS.flatMap((_, i) => {
    const n = groups[i].length
    if (n === 0) return []
    const width = zoneTotalWidth(n)
    const zone: ZoneLayout = { zoneIdx: i, buildings: groups[i], x: curX, width, centerX: curX + width / 2 }
    curX += width + ZONE_GAP
    return [zone]
  })

  return { zones, totalWidth: zones.length === 0 ? 520 : curX - ZONE_GAP }
}

function buildingXInZone(zone: ZoneLayout, bldgIdx: number): number {
  return zone.x + ZONE_PADDING + bldgIdx * BLDG_SPACING
}

function savedGridNodePosition(
  gridCanvasState: GridCanvasState,
  nodeId: string,
  generatedPosition: XYPosition,
): XYPosition {
  return gridCanvasState.nodePositions[nodeId] ?? generatedPosition
}

export function buildGridCanvasPositions(
  buildings: Building[],
  gridCanvasState: GridCanvasState,
): Record<string, XYPosition> {
  const { zones, totalWidth } = computeZoneLayouts(buildings)
  const gridCenterX = totalWidth / 2

  const positions: Record<string, XYPosition> = {
    gridSource: savedGridNodePosition(gridCanvasState, 'gridSource', { x: gridCenterX - GRID_SRC_W / 2, y: GRID_SRC_Y }),
    mvBus: savedGridNodePosition(gridCanvasState, 'mvBus', { x: 0, y: MV_BUS_Y }),
  }

  for (const zone of zones) {
    const z = zone.zoneIdx
    const generatedFeedCX = zone.buildings.length > 0
      ? buildingXInZone(zone, 0) + BLDG_WIDTH / 2
      : zone.centerX
    positions[`transformer-${z}`] = savedGridNodePosition(
      gridCanvasState,
      `transformer-${z}`,
      { x: generatedFeedCX - TX_WIDTH / 2, y: TX_Y },
    )
    positions[`lvBus-${z}`] = savedGridNodePosition(
      gridCanvasState,
      `lvBus-${z}`,
      { x: zone.x, y: LV_TAP_Y },
    )

    zone.buildings.forEach((building, bIdx) => {
      const bx = buildingXInZone(zone, bIdx)
      const tapNodeId = `tap-${building.id}`
      positions[tapNodeId] =
        gridCanvasState.nodePositions[tapNodeId] ??
        { x: bx + BLDG_WIDTH / 2 - TAP_NODE_W / 2, y: TAP_Y }

      const buildingNodeId = `building-${building.id}`
      positions[buildingNodeId] =
        gridCanvasState.nodePositions[buildingNodeId] ??
        gridCanvasState.buildingNodePositions[buildingNodeId] ??
        gridCanvasState.buildingNodePositions[String(building.id)] ??
        { x: bx, y: BLDG_Y }
    })
  }

  return positions
}

function buildingHandleId(index: number): string {
  return BUS_BOTTOM_HANDLES[Math.min(index, BUS_BOTTOM_HANDLES.length - 1)]
}

export function makeGridCanvasConnectionEdge(
  connection: Connection,
  nodePositions: Record<string, XYPosition> = {},
  gridScaleMeters: number = 10
): GridCanvasCustomEdge | null {
  if (!connection.source || !connection.sourceHandle || !connection.target || !connection.targetHandle) {
    return null
  }

  const edge: GridCanvasCustomEdge = {
    id: `custom-${connection.source}-${connection.sourceHandle}-${connection.target}-${connection.targetHandle}`,
    source: connection.source,
    sourceHandle: connection.sourceHandle,
    target: connection.target,
    targetHandle: connection.targetHandle,
  }

  if (nodePositions[connection.source] && nodePositions[connection.target]) {
    return calculateEdgeDistance(edge, nodePositions, gridScaleMeters)
  }

  return edge
}

function customGridCanvasEdge(edge: GridCanvasCustomEdge) {
  const baseEdge = conductorEdge(edge.id, edge.source, edge.sourceHandle, edge.target, edge.targetHandle)
  return {
    ...baseEdge,
    deletable: true,
    selectable: true,
    interactionWidth: 28,
    data: {
      ...baseEdge.data,
      distance_meters: edge.distance_meters,
      label: edge.label,
      cable_type: edge.cable_type,
      waypoints: edge.waypoints,
      max_capacity_kw: edge.max_capacity_kw,
    },
  }
}

export function deleteGridCanvasCustomEdges(
  customEdges: GridCanvasCustomEdge[],
  deletedEdgeIds: string[],
): GridCanvasCustomEdge[] {
  const deletedIds = new Set(deletedEdgeIds)
  return customEdges.filter((edge) => !deletedIds.has(edge.id))
}

export function buildGridCanvasEdges(
  buildings: Building[],
  customEdges: GridCanvasCustomEdge[] = [],
  deletedEdgeIds: string[] = [],
) {
  const { zones } = computeZoneLayouts(buildings)
  const deleted = new Set(deletedEdgeIds)

  const edges = [
    conductorEdge('e-gridSource-mvBus', 'gridSource', 'elec-out', 'mvBus', 'top-center'),
  ]

  for (const zone of zones) {
    const z = zone.zoneIdx
    edges.push(conductorEdge(`e-mvBus-tx-${z}`, 'mvBus', ZONE_HANDLE[z], `transformer-${z}`, 'top'))

    const connectedBuildings = zone.buildings.filter(b => b.connected_to_network)

    if (connectedBuildings.length > 0) {
      edges.push(conductorEdge(`e-tx-lvBus-${z}`, `transformer-${z}`, 'bottom', `lvBus-${z}`, 'top-center'))
      zone.buildings.forEach((building, bIdx) => {
        if (!building.connected_to_network) return

        edges.push(conductorEdge(`e-lv-tap-${building.id}`, `lvBus-${z}`, buildingHandleId(bIdx), `tap-${building.id}`, 'top'))
        edges.push(conductorEdge(`e-tap-bldg-${building.id}`, `tap-${building.id}`, 'bottom', `building-${building.id}`, 'top'))
      })
    }
  }

  const seen = new Set<string>()
  const allEdges = [...edges, ...customEdges.map(e => customGridCanvasEdge(e))].filter((e) => {
    if (seen.has(e.id)) return false
    seen.add(e.id)
    return true
  })
  return deleted.size === 0 ? allEdges : allEdges.filter((e) => !deleted.has(e.id))
}

const BASE_NODE_DATA: Pick<
  EnergyNodeData,
  | 'enabled'
  | 'capacity_kw'
  | 'efficiency'
  | 'storage_kwh'
  | 'heat_demand_kw'
  | 'elec_demand_kw'
  | 'onToggle'
  | 'onSelect'
> = {
  enabled: true,
  capacity_kw: 0,
  efficiency: 1,
  storage_kwh: 0,
  heat_demand_kw: 0,
  elec_demand_kw: 0,
  onToggle: () => undefined,
  onSelect: () => undefined,
}

function assetBadge(assetType: string): string | null {
  const badges: Record<string, string> = {
    SOLAR_PV: 'PV',
    BATTERY: 'BESS',
    HEAT_PUMP: 'HP',
    BOILER: 'Boiler',
    EV_CHARGER: 'EV',
  }
  return badges[assetType] ?? null
}

function assetRow(asset: Asset): { label: string; value: string } {
  const label = assetBadge(asset.asset_type) ?? asset.asset_type
  if (asset.asset_type === 'BATTERY' && asset.storage_kwh != null) {
    return { label, value: `${asset.storage_kwh} kWh / ${asset.capacity_kw} kW` }
  }
  return { label, value: `${asset.capacity_kw} kW` }
}

export function buildGridCanvasNodes({
  buildings,
  assets,
  gridCanvasState,
  selectedNodeId,
  onOpenBuilding,
  onToggleBuildingExpanded,
}: {
  buildings: Building[]
  assets: Asset[]
  gridCanvasState: GridCanvasState
  selectedNodeId: string | null
  onOpenBuilding: (buildingId: number) => void
  onToggleBuildingExpanded: (buildingId: number) => void
}): EnergyFlowNode[] {
  const { zones, totalWidth } = computeZoneLayouts(buildings)
  const positions = buildGridCanvasPositions(buildings, gridCanvasState)

  const BARE: React.CSSProperties = { background: 'transparent', border: 'none', padding: 0, boxShadow: 'none' }
  const mvBusWidth = gridCanvasState.nodeSizes.mvBus?.width ?? totalWidth

  const deletedNodes = new Set(gridCanvasState.deletedNodeIds)

  const backboneNodes: EnergyFlowNode[] = [
    {
      id: 'gridSource',
      type: 'gridNode',
      position: positions.gridSource,
      selectable: true,
      draggable: true,
      selected: false,
      style: BARE,
      data: { ...BASE_NODE_DATA, label: 'Grid source', kind: 'gridNode' as const },
    },
    {
      id: 'mvBus',
      type: 'busBarNode',
      position: positions.mvBus,
      selectable: true,
      draggable: true,
      selected: false,
      style: { ...BARE, width: mvBusWidth },
      data: { ...BASE_NODE_DATA, label: 'MV bus', kind: 'busBarNode' as const } as unknown as EnergyNodeData,
    },
    ...zones.map((zone) => ({
      id: `transformer-${zone.zoneIdx}`,
      type: 'transformerNode',
      position: positions[`transformer-${zone.zoneIdx}`],
      selectable: true,
      draggable: true,
      selected: selectedNodeId === `transformer-${zone.zoneIdx}`,
      style: BARE,
      data: { ...BASE_NODE_DATA, label: `${ZONE_DEFS[zone.zoneIdx].label} Transformer`, kind: 'transformerNode' as const },
    })),
    ...zones.map((zone) => ({
      id: `lvBus-${zone.zoneIdx}`,
      type: 'busBarNode',
      position: positions[`lvBus-${zone.zoneIdx}`],
      selectable: true,
      draggable: true,
      selected: false,
      style: { ...BARE, width: gridCanvasState.nodeSizes[`lvBus-${zone.zoneIdx}`]?.width ?? zone.width },
      data: {
        ...BASE_NODE_DATA,
        label: `${ZONE_DEFS[zone.zoneIdx].label} LV bus`,
        kind: 'busBarNode' as const,
      } as unknown as EnergyNodeData,
    })),
  ]

  const filteredBuildings = buildings.filter(
    (b) => !deletedNodes.has(`building-${b.id}`) && !deletedNodes.has(`tap-${b.id}`),
  )

  const buildingNodes = filteredBuildings.map((building) => {
    const buildingAssets = assets.filter((asset) => asset.building_id === building.id)
    const annualDemand = (building.electricity_demand_kwh_m2_yr ?? 0) * building.floor_area_m2
    const annualHeatDemand = (building.heating_demand_kwh_m2_yr ?? 0) * building.floor_area_m2
    const assetBadges = buildingAssets.flatMap((asset) => {
      const badge = assetBadge(asset.asset_type)
      return badge ? [badge] : []
    })

    return {
      id: `building-${building.id}`,
      type: 'buildingNode',
      deletable: true,
      selectable: true,
      draggable: true,
      position: positions[`building-${building.id}`],
      selected: selectedNodeId === `building-${building.id}`,
      data: {
        ...BASE_NODE_DATA,
        label: building.name,
        kind: 'buildingNode',
        buildingId: building.id,
        buildingType: building.building_type,
        floorAreaM2: building.floor_area_m2,
        connectedToNetwork: building.connected_to_network,
        elec_demand_kw: annualDemand / HOURS_PER_YEAR,
        heat_demand_kw: annualHeatDemand / HOURS_PER_YEAR,
        assetBadges,
        assetRows: buildingAssets.map(assetRow),
        expanded: gridCanvasState.expandedBuildingId === building.id,
        onOpenBuilding,
        onToggleBuildingExpanded,
      },
    } satisfies EnergyFlowNode
  })

  const tapNodes: EnergyFlowNode[] = filteredBuildings.map((building) => ({
    id: `tap-${building.id}`,
    type: 'tapNode',
    deletable: true,
    selectable: true,
    draggable: true,
    position: positions[`tap-${building.id}`],
    selected: selectedNodeId === `tap-${building.id}`,
    style: { background: 'transparent', border: 'none', padding: 0, boxShadow: 'none' },
    data: { ...BASE_NODE_DATA, label: '', kind: 'tapNode' as const },
  }))

  const customTransformers = Object.entries(gridCanvasState.nodePositions)
    .filter(([id]) => id.startsWith('transformer-custom-'))
    .map(([id, position]) => ({
      id,
      type: 'transformerNode' as const,
      position,
      selectable: true,
      draggable: true,
      deletable: true,
      selected: selectedNodeId === id,
      style: BARE,
      data: { ...BASE_NODE_DATA, label: 'Transformer', kind: 'transformerNode' as const },
    }))

  return [...backboneNodes, ...customTransformers, ...tapNodes, ...buildingNodes]
}

export function buildGuidedLayoutPositions(config: SystemConfig): Record<string, XYPosition> {
  const positions = {
    ...GUIDED_BASE_POSITIONS,
    ...(config.nodePositions ?? {}),
  }

  if (config.hasHeatPump && !config.hasBoiler) {
    positions.heatPump = config.nodePositions?.heatPump ?? { x: 860, y: 190 }
  }

  if (!config.hasHeatPump && config.hasBoiler) {
    positions.boiler = config.nodePositions?.boiler ?? { x: 620, y: 24 }
  }

  return positions
}

export function resolveGuidedDropPosition(
  nodeId: GuidedMovableNodeId,
  positions: Record<string, XYPosition>,
): XYPosition {
  return positions[nodeId] ?? GUIDED_BASE_POSITIONS[nodeId]
}

function isResizableBusNode(nodeId: string): boolean {
  return nodeId === 'mvBus' || nodeId.startsWith('lvBus-')
}

export function isPersistedGridCanvasNode(nodeId: string): boolean {
  return (
    nodeId === 'gridSource' ||
    nodeId === 'mvBus' ||
    nodeId.startsWith('lvBus-') ||
    nodeId.startsWith('transformer-') ||
    nodeId.startsWith('building-') ||
    nodeId.startsWith('tap-')
  )
}

export function extractCompletedBusSizeUpdates(
  changes: NodeChange<EnergyFlowNode>[],
): Record<string, GridCanvasNodeSize> {
  return Object.fromEntries(
    changes.flatMap((change) => {
      if (change.type !== 'dimensions' || change.resizing || !isResizableBusNode(change.id)) {
        return []
      }
      const width = change.dimensions?.width
      if (typeof width !== 'number') return []
      const height = change.dimensions?.height
      return [[change.id, {
        width,
        ...(typeof height === 'number' ? { height } : {}),
      }]]
    }),
  )
}

export function mergeGridCanvasNodeUpdates(
  currentNodes: EnergyFlowNode[],
  nextNodes: EnergyFlowNode[],
): EnergyFlowNode[] {
  const currentById = new Map(currentNodes.map((node) => [node.id, node]))

  return nextNodes.map((nextNode) => {
    const currentNode = currentById.get(nextNode.id)
    if (!currentNode) return nextNode

    const shouldPreserveInteractivePosition =
      currentNode.dragging === true ||
      isPersistedGridCanvasNode(currentNode.id)

    const position = shouldPreserveInteractivePosition ? currentNode.position : nextNode.position

    const positionUnchanged =
      currentNode.position.x === position.x && currentNode.position.y === position.y
    const selectedUnchanged = currentNode.selected === nextNode.selected
    const styleUnchanged = currentNode.style === nextNode.style
    const badgesUnchanged =
      (currentNode.data as { assetBadges?: string[] }).assetBadges?.join() ===
      (nextNode.data as { assetBadges?: string[] }).assetBadges?.join()
    const expandedUnchanged =
      (currentNode.data as { expanded?: boolean }).expanded ===
      (nextNode.data as { expanded?: boolean }).expanded
    const connectedUnchanged =
      (currentNode.data as { connectedToNetwork?: boolean }).connectedToNetwork ===
      (nextNode.data as { connectedToNetwork?: boolean }).connectedToNetwork

    if (positionUnchanged && selectedUnchanged && styleUnchanged && badgesUnchanged && expandedUnchanged && connectedUnchanged) {
      return currentNode
    }

    return {
      ...nextNode,
      position,
      dragging: currentNode.dragging,
    }
  })
}

function _buildNodes(
  config: SystemConfig,
  liveSnapshot: PlannerLiveSnapshot | null | undefined,
  onToggle: (id: string) => void,
  onSelect: (id: string) => void,
  selectedNodeId: string | null,
  lecs: FlowLec[] = [],
) {
  const DEFAULT: NodeState = {
    enabled: true,
    capacity_kw: 0,
    efficiency: 1,
    storage_kwh: 0,
    description: '',
    label: '',
    pv_factor: 1,
    battery_scale: 1,
    battery_rate: 0,
    battery_use: 100,
    soc_min: 20,
    soc_max: 90,
    initial_soc: 50,
    end_soc: 50,
    ramp_rate_kw: 0,
    cycle_limit_per_day: 1,
    charge_efficiency: 95,
    discharge_efficiency: 95,
    power_contract_kw: 0,
  }
  const positions = buildGuidedLayoutPositions(config)

  function make(id: string, label: string, kind: EnergyNodeData['kind']): EnergyNodeData {
    const s = config.nodeStates[id] ?? DEFAULT
    const enabled =
      id === 'heatDemand'
        ? config.hasHeatPump || config.hasBoiler
        : s.enabled
    return {
      label: s.label?.trim() || label,
      kind,
      enabled,
      capacity_kw: s.capacity_kw,
      efficiency: s.efficiency,
      storage_kwh: s.storage_kwh,
      pv_factor: s.pv_factor,
      battery_scale: s.battery_scale,
      battery_rate: s.battery_rate,
      battery_use: s.battery_use,
      soc_min: s.soc_min,
      soc_max: s.soc_max,
      initial_soc: s.initial_soc,
      end_soc: s.end_soc,
      ramp_rate_kw: s.ramp_rate_kw,
      cycle_limit_per_day: s.cycle_limit_per_day,
      charge_efficiency: s.charge_efficiency,
      discharge_efficiency: s.discharge_efficiency,
      power_contract_kw: s.power_contract_kw,
      heat_demand_kw: config.heat_demand_kw,
      elec_demand_kw: config.elec_demand_kw,
      live_data_available: liveSnapshot?.hasCompletedRun ?? false,
      live_pv_generation_kw: liveSnapshot?.pvGenerationKw ?? null,
      live_battery_soc_pct: liveSnapshot?.batterySocPct ?? null,
      live_building_demand_kw: liveSnapshot?.buildingDemandKw ?? null,
      onToggle,
      onSelect,
    }
  }

  const nodes = []
  nodes.push({ id: 'grid', type: 'gridNode', position: positions.grid, selected: selectedNodeId === 'grid', draggable: false, data: make('grid', 'Electricity grid', 'gridNode') })
  if (config.hasBess) {
    nodes.push({ id: 'bessTap', type: 'junctionNode', position: positions.bessTap, selected: false, draggable: false, selectable: false, data: { carrier: 'electricity' } as unknown as EnergyNodeData })
  }
  if (config.hasPv) {
    nodes.push({ id: 'pvTap', type: 'junctionNode', position: positions.pvTap, selected: false, draggable: false, selectable: false, data: { carrier: 'electricity' } as unknown as EnergyNodeData })
  }
  if (config.hasHeatPump) {
    nodes.push({ id: 'hpTap', type: 'junctionNode', position: positions.hpTap, selected: false, draggable: false, selectable: false, data: { carrier: 'electricity' } as unknown as EnergyNodeData })
    nodes.push({ id: 'hpHeatTap', type: 'junctionNode', position: positions.hpHeatTap, selected: false, draggable: false, selectable: false, data: { carrier: 'heat' } as unknown as EnergyNodeData })
  }
  if (config.hasBoiler) {
    nodes.push({ id: 'boilerHeatTap', type: 'junctionNode', position: positions.boilerHeatTap, selected: false, draggable: false, selectable: false, data: { carrier: 'heat' } as unknown as EnergyNodeData })
  }
  if (config.hasBess) nodes.push({ id: 'bess', type: 'bessNode', position: positions.bess, selected: selectedNodeId === 'bess', data: make('bess', 'Battery (BESS)', 'bessNode') })
  if (config.hasPv) nodes.push({ id: 'pv', type: 'pvNode', position: positions.pv, selected: selectedNodeId === 'pv', data: make('pv', 'Photovoltaic', 'pvNode') })
  if (config.hasHeatPump) nodes.push({ id: 'heatPump', type: 'heatPumpNode', position: positions.heatPump, selected: selectedNodeId === 'heatPump', data: make('heatPump', 'Heat pump', 'heatPumpNode') })
  if (config.hasBoiler) nodes.push({ id: 'boiler', type: 'boilerNode', position: positions.boiler, selected: selectedNodeId === 'boiler', data: make('boiler', 'Gas boiler', 'boilerNode') })
  nodes.push({ id: 'elecDemand', type: 'electricityDemandNode', position: positions.elecDemand, selected: selectedNodeId === 'elecDemand', draggable: false, data: make('elecDemand', 'Electricity demand', 'electricityDemandNode') })
  nodes.push({ id: 'heatDemand', type: 'heatDemandNode', position: positions.heatDemand, selected: selectedNodeId === 'heatDemand', draggable: false, data: make('heatDemand', 'Heat demand', 'heatDemandNode') })
  lecs.forEach((lec, index) => {
    const nodeId = `lec-${lec.id}`
    nodes.push({
      id: nodeId,
      type: 'lecNode',
      position: positions[nodeId] ?? { x: 360 + index * 150, y: 390 },
      selected: selectedNodeId === nodeId,
      data: {
        ...make(nodeId, lec.name, 'lecNode'),
        lecId: lec.id,
        buildingCount: lec.building_ids?.length ?? 0,
      },
    })
  })

  return nodes
}

/** Public alias for tests that reference buildNodes directly. */
export const buildNodes = _buildNodes

export function buildGuidedEdges(config: SystemConfig, lecs: FlowLec[] = []) {
  const es = []
  const pvOn = config.nodeStates.pv?.enabled ?? true
  const bessOn = config.nodeStates.bess?.enabled ?? true
  const hpOn = config.nodeStates.heatPump?.enabled ?? true
  const boilerOn = config.nodeStates.boiler?.enabled ?? true

  const electricityPath = [
    'grid',
    ...(config.hasBess ? ['bessTap'] : []),
    ...(config.hasPv ? ['pvTap'] : []),
    ...(config.hasHeatPump ? ['hpTap'] : []),
    'elecDemand',
  ]

  electricityPath.slice(0, -1).forEach((source, index) => {
    const target = electricityPath[index + 1]
    const sourceHandle = source === 'grid' ? 'elec-out' : 'right'
    const targetHandle = target === 'elecDemand' ? 'elec-in' : 'left'
    const isFirst = index === 0
    const isToDemand = target === 'elecDemand'
    es.push(conductorEdge(`e-${source}-${target}`, source, sourceHandle, target, targetHandle, false, isToDemand, isFirst))
  })

  if (config.hasPv && pvOn) {
    es.push(elecEdge('e-pv-line', 'pv', 'elec-out', 'pvTap', 'top-in'))
  }

  if (config.hasBess && bessOn) {
    es.push(elecEdge('e-bess-line', 'bessTap', 'bottom-out', 'bess', 'elec-in', undefined, true))
  }

  if (config.hasHeatPump && hpOn) {
    es.push(elecEdge('e-line-hp', 'hpTap', 'top-out', 'heatPump', 'elec-in'))
    es.push(heatEdge('e-hp-demand', 'heatPump', 'heat-out', 'hpHeatTap', 'bottom-in'))
  }

  if (config.hasBoiler && boilerOn) {
    es.push(heatEdge('e-boiler-demand', 'boiler', 'heat-out', 'boilerHeatTap', 'left'))
  }

  const heatPath = [
    ...(config.hasBoiler ? ['boilerHeatTap'] : []),
    ...(config.hasHeatPump ? ['hpHeatTap'] : []),
    'heatDemand',
  ]

  heatPath.slice(0, -1).forEach((source, index) => {
    const target = heatPath[index + 1]
    const sourceHandle = 'right'
    const targetHandle = target === 'heatDemand' ? 'heat-in' : 'left'
    es.push(heatConductorEdge(`e-${source}-${target}`, source, sourceHandle, target, targetHandle))
  })

  lecs.forEach((lec) => {
    es.push(
      elecEdge(`e-grid-lec-${lec.id}`, 'grid', 'elec-out', `lec-${lec.id}`, 'elec-in'),
    )
  })

  return es
}
