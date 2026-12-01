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
  label?: string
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
 *
 * `zoneLabels` names the zones by their index ("Residential", ...), so the tree reads like the diagram.
 */
export function buildTopologyTree(
  buildings: BuildingInput[],
  _lecs: LecInput[],
  _customEdges: GridCanvasCustomEdge[],
  zoneLabels: readonly string[] = [],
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
        voltage_level: '0.4 kV',
      },
    }))

    const lvBus: TopologyNode = {
      id: `lvBus-${zoneIdx}`,
      type: 'lv-bus',
      label: zoneLabels[zoneIdx] ? `${zoneLabels[zoneIdx]} LV bus` : `LV bus ${zoneIdx + 1}`,
      children: buildingNodes,
      metadata: { voltage_level: '0.4 kV' },
    }

    const transformer: TopologyNode = {
      id: `transformer-${zoneIdx}`,
      type: 'transformer',
      label: zoneLabels[zoneIdx] ? `${zoneLabels[zoneIdx]} Transformer` : `Transformer ${zoneIdx + 1}`,
      children: [lvBus],
      metadata: { voltage_level: '10/0.4 kV' },
    }

    transformerNodes.push(transformer)
  }

  const mvBus: TopologyNode = {
    id: 'mvBus',
    type: 'substation',
    label: 'MV bus',
    children: transformerNodes,
    metadata: { voltage_level: '10 kV' },
  }

  return {
    id: 'gridSource',
    type: 'grid-source',
    label: 'Grid source',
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
    label: edge.label,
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

const NODE_WIDTH = 220
const NODE_HEIGHT = 60
const LEVEL_GAP = 100
const SIBLING_GAP = 48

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

/** Geometry of the power-system diagram: equipment as cards, buses as bars, feeders as orthogonal drops. */
export const DIAGRAM = {
  cardWidth: NODE_WIDTH,
  cardHeight: 64,
  barHeight: 24,
  /** How far a bar runs past the outermost feeder it carries, so its label has room. */
  barReach: 120,
  levelGap: 48,
} as const

export interface DiagramBox {
  node: TopologyNode
  kind: 'card' | 'bar'
  /** The node's column: where feeders meet a card. */
  x: number
  left: number
  top: number
  width: number
  height: number
}

interface DiagramPoint {
  x: number
  y: number
}

export interface DiagramFeeder {
  id: string
  parentId: string
  childId: string
  /** Corner points of the orthogonal route, from the parent to the child. */
  points: DiagramPoint[]
  /** Where the feeder joins a bus bar. */
  taps: DiagramPoint[]
  labelAt: DiagramPoint
}

export interface PowerDiagramLayout {
  boxes: DiagramBox[]
  feeders: DiagramFeeder[]
  bounds: { left: number; top: number; right: number; bottom: number }
}

/**
 * Lay the tree out as a single-line diagram. Every level is a row: buses are bars that run under or
 * over the feeders they carry, and a feeder leaves a bar at the column of the equipment it feeds, so it
 * runs straight down; it only steps sideways when the two ends do not share a column.
 */
export function layoutPowerDiagram(
  flat: FlatTopologyNode[],
  cardHeight: (node: TopologyNode) => number = () => DIAGRAM.cardHeight,
): PowerDiagramLayout {
  const columnOf = new Map(flat.map((item) => [item.node.id, item.x]))
  const isBar = (node: TopologyNode) => node.type === 'substation' || node.type === 'lv-bus'
  const heightOf = (node: TopologyNode) => (isBar(node) ? DIAGRAM.barHeight : cardHeight(node))

  const rowHeight: number[] = []
  for (const { node, depth } of flat) rowHeight[depth] = Math.max(rowHeight[depth] ?? 0, heightOf(node))
  const rowTop: number[] = []
  rowHeight.forEach((_, depth) => {
    rowTop[depth] = depth === 0 ? 0 : rowTop[depth - 1] + rowHeight[depth - 1] + DIAGRAM.levelGap
  })

  const boxes = new Map<string, DiagramBox>()
  for (const { node, depth, x } of flat) {
    if (isBar(node)) {
      const columns = [x, ...node.children.map((child) => columnOf.get(child.id) ?? x)]
      const left = Math.min(...columns) - DIAGRAM.barReach
      const right = Math.max(...columns) + DIAGRAM.barReach
      boxes.set(node.id, { node, kind: 'bar', x, left, top: rowTop[depth], width: right - left, height: DIAGRAM.barHeight })
    } else {
      boxes.set(node.id, { node, kind: 'card', x, left: x - DIAGRAM.cardWidth / 2, top: rowTop[depth], width: DIAGRAM.cardWidth, height: heightOf(node) })
    }
  }

  const feeders: DiagramFeeder[] = []
  for (const { node, parentId } of flat) {
    const parent = parentId ? boxes.get(parentId) : undefined
    const child = boxes.get(node.id)
    if (!parent || !child) continue
    const startX = parent.kind === 'bar' ? Math.min(Math.max(child.x, parent.left), parent.left + parent.width) : parent.x
    const endX = child.kind === 'bar' ? Math.min(Math.max(startX, child.left), child.left + child.width) : child.x
    const startY = parent.top + parent.height
    const endY = child.top
    const midY = (startY + endY) / 2
    feeders.push({
      id: `${parent.node.id}>${node.id}`,
      parentId: parent.node.id,
      childId: node.id,
      points: startX === endX
        ? [{ x: startX, y: startY }, { x: endX, y: endY }]
        : [{ x: startX, y: startY }, { x: startX, y: midY }, { x: endX, y: midY }, { x: endX, y: endY }],
      taps: [
        ...(parent.kind === 'bar' ? [{ x: startX, y: startY }] : []),
        ...(child.kind === 'bar' ? [{ x: endX, y: endY }] : []),
      ],
      labelAt: { x: endX, y: midY },
    })
  }

  const all = [...boxes.values()]
  return {
    boxes: all,
    feeders,
    bounds: {
      left: Math.min(...all.map((box) => box.left)),
      top: Math.min(...all.map((box) => box.top)),
      right: Math.max(...all.map((box) => box.left + box.width)),
      bottom: Math.max(...all.map((box) => box.top + box.height)),
    },
  }
}

/**
 * The cable the user drew for each feeder, keyed by feeder id. A tap stands for the building behind
 * it, so a link from a bus to a tap labels the feeder that reaches that building.
 */
export function resolveFeederCables(
  cables: TopologyEdgeLabel[],
  feeders: DiagramFeeder[],
): Map<string, TopologyEdgeLabel> {
  const nodeOf = (id: string) => (id.startsWith('tap-') ? `building-${id.slice(4)}` : id)
  const byEnds = new Map<string, TopologyEdgeLabel>()
  for (const cable of cables) {
    const from = nodeOf(cable.from)
    const to = nodeOf(cable.to)
    if (from === to) continue
    for (const key of [`${from}>${to}`, `${to}>${from}`]) if (!byEnds.has(key)) byEnds.set(key, cable)
  }
  const resolved = new Map<string, TopologyEdgeLabel>()
  for (const feeder of feeders) {
    const cable = byEnds.get(feeder.id)
    if (cable) resolved.set(feeder.id, cable)
  }
  return resolved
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
