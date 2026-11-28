import type { GridCanvasCustomEdge } from './environment-metadata'

export type TopologyNodeType = 'grid-source' | 'substation' | 'transformer' | 'lv-bus' | 'building'

export interface TopologyNode {
  id: string
  type: TopologyNodeType
  label: string
  children: TopologyNode[]
  metadata: {
    capacity_kw?: number
    utilization_pct?: number
    voltage_level?: string
    lec_id?: number | null
    building_id?: number | null
  }
}

export interface TopologyEdgeLabel {
  from: string
  to: string
  voltage_level?: string
  cable_length_m?: number
  cable_type?: GridCanvasCustomEdge['cable_type']
  capacity_kw?: number
  utilization_pct?: number
}

type TopologyWarningSeverity = 'warning' | 'error'

interface TopologyWarning {
  code: 'building_unconnected' | 'cycle_detected'
  nodeId: string
  message: string
  severity: TopologyWarningSeverity
}

export interface TopologyDiagnostics {
  warnings: TopologyWarning[]
}

interface BuildingInput {
  id: number
  name: string
  zone_index?: number
  connected_to_network: boolean
  lec_id?: number | null
}

interface LecInput {
  id: number
  name: string
}

/**
 * Build a hierarchical tree from buildings and grid canvas state.
 * Structure: Grid Source -> MV Bus -> Transformer(s) -> LV Bus -> Building(s)
 */
export function buildTopologyTree(
  buildings: BuildingInput[],
  _lecs: LecInput[],
  _customEdges: GridCanvasCustomEdge[],
): TopologyNode {
  // Group buildings by zone
  const zoneMap = new Map<number, BuildingInput[]>()
  for (const b of buildings) {
    if (!b.connected_to_network) continue
    const zoneIdx = b.zone_index ?? 0
    const existing = zoneMap.get(zoneIdx) ?? []
    zoneMap.set(zoneIdx, [...existing, b])
  }

  // Build zone subtrees
  const transformerNodes: TopologyNode[] = []
  for (const [zoneIdx, zoneBuildings] of [...zoneMap.entries()].sort((a, b) => a[0] - b[0])) {
    const buildingNodes: TopologyNode[] = zoneBuildings.map(b => ({
      id: `building-${b.id}`,
      type: 'building' as TopologyNodeType,
      label: b.name,
      children: [],
      metadata: {
        building_id: b.id,
        lec_id: b.lec_id ?? null,
      },
    }))

    const lvBus: TopologyNode = {
      id: `lvBus-${zoneIdx}`,
      type: 'lv-bus',
      label: `LV Bus ${zoneIdx + 1}`,
      children: buildingNodes,
      metadata: { voltage_level: '0.4 kV' },
    }

    const transformer: TopologyNode = {
      id: `transformer-${zoneIdx}`,
      type: 'transformer',
      label: `Transformer ${zoneIdx + 1}`,
      children: [lvBus],
      metadata: { voltage_level: '10/0.4 kV' },
    }

    transformerNodes.push(transformer)
  }

  const mvBus: TopologyNode = {
    id: 'mvBus',
    type: 'substation',
    label: 'MV Bus',
    children: transformerNodes,
    metadata: { voltage_level: '10 kV' },
  }

  return {
    id: 'gridSource',
    type: 'grid-source',
    label: 'Grid Connection',
    children: [mvBus],
    metadata: { voltage_level: '110/10 kV' },
  }
}

export function buildTopologyEdgeLabels(
  customEdges: GridCanvasCustomEdge[],
): TopologyEdgeLabel[] {
  return customEdges.map((edge) => ({
    from: edge.source,
    to: edge.target,
    cable_length_m: edge.distance_meters,
    cable_type: edge.cable_type,
    capacity_kw: edge.max_capacity_kw,
  }))
}

function findCycle(edges: GridCanvasCustomEdge[]): string[] | null {
  const adjacency = new Map<string, string[]>()
  for (const edge of edges) {
    const existing = adjacency.get(edge.source) ?? []
    adjacency.set(edge.source, [...existing, edge.target])
  }

  const visited = new Set<string>()
  const visiting = new Set<string>()
  const path: string[] = []

  function visit(nodeId: string): string[] | null {
    if (visiting.has(nodeId)) {
      const cycleStart = path.indexOf(nodeId)
      return cycleStart >= 0 ? [...path.slice(cycleStart), nodeId] : [nodeId]
    }
    if (visited.has(nodeId)) {
      return null
    }

    visiting.add(nodeId)
    path.push(nodeId)
    for (const nextId of adjacency.get(nodeId) ?? []) {
      const cycle = visit(nextId)
      if (cycle) {
        return cycle
      }
    }
    path.pop()
    visiting.delete(nodeId)
    visited.add(nodeId)
    return null
  }

  for (const nodeId of adjacency.keys()) {
    const cycle = visit(nodeId)
    if (cycle) {
      return cycle
    }
  }

  return null
}

export function getTopologyDiagnostics(
  buildings: BuildingInput[],
  customEdges: GridCanvasCustomEdge[],
): TopologyDiagnostics {
  const unconnectedWarnings: TopologyWarning[] = buildings
    .filter((building) => !building.connected_to_network)
    .map((building) => ({
      code: 'building_unconnected',
      nodeId: `building-${building.id}`,
      message: `${building.name} is not connected to the network topology.`,
      severity: 'warning',
    }))

  const cycle = findCycle(customEdges)
  const cycleWarnings: TopologyWarning[] = cycle
    ? [
        {
          code: 'cycle_detected',
          nodeId: cycle[0] ?? 'topology',
          message: `Topology connection cycle detected: ${cycle.join(' -> ')}.`,
          severity: 'error',
        },
      ]
    : []

  return {
    warnings: [...unconnectedWarnings, ...cycleWarnings],
  }
}

/** Flat positioned node for rendering */
export interface FlatTopologyNode {
  node: TopologyNode
  depth: number
  x: number
  y: number
  parentId: string | null
}

const NODE_WIDTH = 160
const NODE_HEIGHT = 60
const LEVEL_GAP = 100
const SIBLING_GAP = 40

/** Compute subtree width for layout */
function subtreeWidth(node: TopologyNode): number {
  if (node.children.length === 0) return NODE_WIDTH
  const childrenWidth = node.children.reduce(
    (sum, child) => sum + subtreeWidth(child), 0,
  )
  return childrenWidth + (node.children.length - 1) * SIBLING_GAP
}

/**
 * Lay out a tree top-down, returning flat positioned nodes.
 */
export function layoutTopologyTree(root: TopologyNode): FlatTopologyNode[] {
  const result: FlatTopologyNode[] = []

  function layoutNode(
    node: TopologyNode,
    depth: number,
    leftX: number,
    parentId: string | null,
  ): void {
    const width = subtreeWidth(node)
    const x = leftX + width / 2
    const y = depth * (NODE_HEIGHT + LEVEL_GAP)

    result.push({ node, depth, x, y, parentId })

    let childLeft = leftX
    for (const child of node.children) {
      const childWidth = subtreeWidth(child)
      layoutNode(child, depth + 1, childLeft, node.id)
      childLeft += childWidth + SIBLING_GAP
    }
  }

  layoutNode(root, 0, 0, null)
  return result
}

/**
 * Filter topology tree by criteria, returning a pruned copy.
 */
export function filterTopologyTree(
  root: TopologyNode,
  filter: {
    lecId?: number | null
    voltageLevel?: string
    nodeType?: TopologyNodeType
  },
): TopologyNode {
  function shouldInclude(node: TopologyNode): boolean {
    if (filter.nodeType && node.type !== filter.nodeType) return false
    if (filter.voltageLevel && node.metadata.voltage_level !== filter.voltageLevel) return false
    if (filter.lecId != null && node.type === 'building' && node.metadata.lec_id !== filter.lecId) return false
    return true
  }

  function pruneNode(node: TopologyNode): TopologyNode | null {
    const filteredChildren = node.children
      .map(pruneNode)
      .filter((n): n is TopologyNode => n !== null)

    if (shouldInclude(node) || filteredChildren.length > 0) {
      return { ...node, children: filteredChildren }
    }
    return null
  }

  return pruneNode(root) ?? root
}
