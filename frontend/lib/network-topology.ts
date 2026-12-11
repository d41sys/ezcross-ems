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

function isFiniteNonNegativeNumber(value: unknown): value is number {
  return typeof value === 'number' && Number.isFinite(value) && value >= 0
}

function isNonEmptyString(value: unknown): value is string {
  return typeof value === 'string' && value.trim().length > 0
}

function normalizeZoneIndex(value: unknown): number {
  return typeof value === 'number' && Number.isFinite(value) && value >= 0
    ? Math.floor(value)
    : 0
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
  const safeBuildings = Array.isArray(buildings) ? buildings : []
  const safeZoneLabels = Array.isArray(zoneLabels) ? zoneLabels : []

  // Group buildings by zone (deduplicating repeated building IDs)
  const zoneMap = new Map<number, BuildingInput[]>()
  const seenBuildingIds = new Set<number>()
  for (const b of safeBuildings) {
    if (!b || typeof b !== 'object' || !b.connected_to_network) continue
    if (typeof b.id !== 'number' || !Number.isFinite(b.id) || seenBuildingIds.has(b.id)) continue
    seenBuildingIds.add(b.id)
    const zoneIdx = normalizeZoneIndex(b.zone_index)
    const existing = zoneMap.get(zoneIdx) ?? []
    zoneMap.set(zoneIdx, [...existing, b])
  }

  // Build zone subtrees
  const transformerNodes: TopologyNode[] = []
  for (const [zoneIdx, zoneBuildings] of [...zoneMap.entries()].sort((a, b) => a[0] - b[0])) {
    const rawZoneLabel = safeZoneLabels[zoneIdx]
    const zoneLabel = typeof rawZoneLabel === 'string' && rawZoneLabel.trim() ? rawZoneLabel.trim() : ''

    const buildingNodes: TopologyNode[] = zoneBuildings.map(b => ({
      id: `building-${b.id}`,
      type: 'building' as TopologyNodeType,
      label: typeof b.name === 'string' ? b.name : '',
      children: [],
      metadata: {
        building_id: b.id,
        lec_id: typeof b.lec_id === 'number' && Number.isFinite(b.lec_id) ? b.lec_id : null,
        voltage_level: '0.4 kV',
      },
    }))

    const lvBus: TopologyNode = {
      id: `lvBus-${zoneIdx}`,
      type: 'lv-bus',
      label: zoneLabel ? `${zoneLabel} LV bus` : `LV bus ${zoneIdx + 1}`,
      children: buildingNodes,
      metadata: { voltage_level: '0.4 kV' },
    }

    const transformer: TopologyNode = {
      id: `transformer-${zoneIdx}`,
      type: 'transformer',
      label: zoneLabel ? `${zoneLabel} Transformer` : `Transformer ${zoneIdx + 1}`,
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
  if (!Array.isArray(customEdges)) return []
  return customEdges.flatMap((edge) => {
    if (!edge || typeof edge !== 'object' || !isNonEmptyString(edge.source) || !isNonEmptyString(edge.target)) {
      return []
    }
    return [
      {
        from: edge.source,
        to: edge.target,
        label: typeof edge.label === 'string' ? edge.label : undefined,
        cable_length_m: isFiniteNonNegativeNumber(edge.distance_meters) ? edge.distance_meters : undefined,
        cable_type: edge.cable_type,
        capacity_kw: isFiniteNonNegativeNumber(edge.max_capacity_kw) ? edge.max_capacity_kw : undefined,
      },
    ]
  })
}

function findCycle(edges: GridCanvasCustomEdge[]): string[] | null {
  if (!Array.isArray(edges)) return null

  const adjacency = new Map<string, Set<string>>()
  for (const edge of edges) {
    if (!edge || typeof edge !== 'object' || !isNonEmptyString(edge.source) || !isNonEmptyString(edge.target)) {
      continue
    }
    let targets = adjacency.get(edge.source)
    if (!targets) {
      targets = new Set<string>()
      adjacency.set(edge.source, targets)
    }
    targets.add(edge.target)
  }

  const visited = new Set<string>()
  const visiting = new Set<string>()
  const path: string[] = []

  for (const startId of adjacency.keys()) {
    if (visited.has(startId)) continue

    const stack: Array<{ nodeId: string; neighbors: string[]; index: number }> = [
      { nodeId: startId, neighbors: [...(adjacency.get(startId) ?? [])], index: 0 },
    ]
    visiting.add(startId)
    path.push(startId)

    while (stack.length > 0) {
      const frame = stack[stack.length - 1]
      if (frame.index >= frame.neighbors.length) {
        stack.pop()
        path.pop()
        visiting.delete(frame.nodeId)
        visited.add(frame.nodeId)
        continue
      }

      const nextId = frame.neighbors[frame.index]
      frame.index += 1

      if (visiting.has(nextId)) {
        const cycleStart = path.indexOf(nextId)
        return cycleStart >= 0 ? [...path.slice(cycleStart), nextId] : [nextId]
      }
      if (visited.has(nextId)) {
        continue
      }

      visiting.add(nextId)
      path.push(nextId)
      stack.push({
        nodeId: nextId,
        neighbors: [...(adjacency.get(nextId) ?? [])],
        index: 0,
      })
    }
  }

  return null
}

export function getTopologyDiagnostics(
  buildings: BuildingInput[],
  customEdges: GridCanvasCustomEdge[],
): TopologyDiagnostics {
  const safeBuildings = Array.isArray(buildings) ? buildings : []
  const unconnectedWarnings: TopologyWarning[] = safeBuildings
    .filter((building) => building && typeof building === 'object' && !building.connected_to_network)
    .map((building) => ({
      code: 'building_unconnected',
      nodeId: `building-${building.id}`,
      message: `${typeof building.name === 'string' ? building.name : ''} is not connected to the network topology.`,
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

function safeChildren(node: TopologyNode): TopologyNode[] {
  return Array.isArray(node.children)
    ? node.children.filter((child): child is TopologyNode => child != null && typeof child === 'object')
    : []
}

function buildSpanningTree(root: TopologyNode): {
  order: TopologyNode[]
  spanningChildren: Map<TopologyNode, TopologyNode[]>
} {
  // Build an acyclic spanning view so cyclic graphs and DAGs stay O(N) without recursion.
  const spanningChildren = new Map<TopologyNode, TopologyNode[]>()
  const seen = new Set<TopologyNode>([root])
  const order: TopologyNode[] = [root]

  for (let i = 0; i < order.length; i += 1) {
    const current = order[i]
    const uniqueChildren: TopologyNode[] = []
    for (const child of safeChildren(current)) {
      if (seen.has(child)) continue
      seen.add(child)
      uniqueChildren.push(child)
      order.push(child)
    }
    spanningChildren.set(current, uniqueChildren)
  }

  return { order, spanningChildren }
}

/**
 * Lay out a tree top-down, returning flat positioned nodes.
 * Cycle-safe and O(N): any back-edge or duplicate node reference is skipped.
 */
export function layoutTopologyTree(root: TopologyNode): FlatTopologyNode[] {
  if (!root || typeof root !== 'object') return []

  const { order, spanningChildren } = buildSpanningTree(root)

  // Compute subtree widths bottom-up in O(N).
  const widthOf = new Map<TopologyNode, number>()
  for (let i = order.length - 1; i >= 0; i -= 1) {
    const current = order[i]
    const children = spanningChildren.get(current) ?? []
    if (children.length === 0) {
      widthOf.set(current, NODE_WIDTH)
    } else {
      let childrenWidth = 0
      for (const child of children) {
        childrenWidth += widthOf.get(child) ?? NODE_WIDTH
      }
      widthOf.set(current, childrenWidth + (children.length - 1) * SIBLING_GAP)
    }
  }

  const result: FlatTopologyNode[] = []
  const stack: Array<{ node: TopologyNode; depth: number; leftX: number; parentId: string | null }> = [
    { node: root, depth: 0, leftX: 0, parentId: null },
  ]

  while (stack.length > 0) {
    const current = stack.pop()!
    const width = widthOf.get(current.node) ?? NODE_WIDTH
    const x = current.leftX + width / 2
    const y = current.depth * (NODE_HEIGHT + LEVEL_GAP)

    result.push({
      node: current.node,
      depth: current.depth,
      x,
      y,
      parentId: current.parentId,
    })

    const children = spanningChildren.get(current.node) ?? []
    let childLeft = current.leftX
    const childFrames: Array<{ node: TopologyNode; depth: number; leftX: number; parentId: string | null }> = []
    for (const child of children) {
      const childWidth = widthOf.get(child) ?? NODE_WIDTH
      childFrames.push({
        node: child,
        depth: current.depth + 1,
        leftX: childLeft,
        parentId: current.node.id,
      })
      childLeft += childWidth + SIBLING_GAP
    }
    // Push in reverse so children are emitted in left-to-right pre-order.
    for (let i = childFrames.length - 1; i >= 0; i -= 1) {
      stack.push(childFrames[i])
    }
  }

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
  const safeFlat = Array.isArray(flat)
    ? flat.filter((item): item is FlatTopologyNode => Boolean(item && item.node && typeof item.node.id === 'string'))
    : []

  if (safeFlat.length === 0) {
    return {
      boxes: [],
      feeders: [],
      bounds: { left: 0, top: 0, right: 0, bottom: 0 },
    }
  }

  const normalizedFlat = safeFlat.map((item) => ({
    ...item,
    depth: typeof item.depth === 'number' && Number.isFinite(item.depth) && item.depth >= 0
      ? Math.floor(item.depth)
      : 0,
    x: typeof item.x === 'number' && Number.isFinite(item.x) ? item.x : 0,
  }))

  const columnOf = new Map(normalizedFlat.map((item) => [item.node.id, item.x]))
  const isBar = (node: TopologyNode) => node.type === 'substation' || node.type === 'lv-bus'
  const heightOf = (node: TopologyNode) => {
    if (isBar(node)) return DIAGRAM.barHeight
    const computed = cardHeight(node)
    return typeof computed === 'number' && Number.isFinite(computed) && computed > 0
      ? computed
      : DIAGRAM.cardHeight
  }

  const rowHeight = new Map<number, number>()
  for (const { node, depth } of normalizedFlat) {
    rowHeight.set(depth, Math.max(rowHeight.get(depth) ?? 0, heightOf(node)))
  }

  const sortedDepths = [...rowHeight.keys()].sort((a, b) => a - b)
  const rowTop = new Map<number, number>()
  let currentTop = 0
  for (const depth of sortedDepths) {
    rowTop.set(depth, currentTop)
    currentTop += (rowHeight.get(depth) ?? 0) + DIAGRAM.levelGap
  }

  const boxes = new Map<string, DiagramBox>()
  for (const { node, depth, x } of normalizedFlat) {
    const top = rowTop.get(depth) ?? 0
    if (isBar(node)) {
      let minCol = x
      let maxCol = x
      for (const child of safeChildren(node)) {
        const col = columnOf.get(child.id)
        if (col !== undefined && Number.isFinite(col)) {
          if (col < minCol) minCol = col
          if (col > maxCol) maxCol = col
        }
      }
      const left = minCol - DIAGRAM.barReach
      const right = maxCol + DIAGRAM.barReach
      boxes.set(node.id, { node, kind: 'bar', x, left, top, width: right - left, height: DIAGRAM.barHeight })
    } else {
      boxes.set(node.id, { node, kind: 'card', x, left: x - DIAGRAM.cardWidth / 2, top, width: DIAGRAM.cardWidth, height: heightOf(node) })
    }
  }

  const feeders: DiagramFeeder[] = []
  const seenFeederIds = new Set<string>()
  for (const { node, parentId } of normalizedFlat) {
    if (!parentId || parentId === node.id) continue
    const parent = boxes.get(parentId)
    const child = boxes.get(node.id)
    if (!parent || !child) continue
    const feederId = `${parent.node.id}>${node.id}`
    if (seenFeederIds.has(feederId)) continue
    seenFeederIds.add(feederId)

    const startX = parent.kind === 'bar' ? Math.min(Math.max(child.x, parent.left), parent.left + parent.width) : parent.x
    const endX = child.kind === 'bar' ? Math.min(Math.max(startX, child.left), child.left + child.width) : child.x
    const startY = parent.top + parent.height
    const endY = child.top
    const midY = (startY + endY) / 2
    feeders.push({
      id: feederId,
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
  let left = Infinity
  let top = Infinity
  let right = -Infinity
  let bottom = -Infinity
  for (const box of all) {
    if (box.left < left) left = box.left
    if (box.top < top) top = box.top
    if (box.left + box.width > right) right = box.left + box.width
    if (box.top + box.height > bottom) bottom = box.top + box.height
  }

  return {
    boxes: all,
    feeders,
    bounds: all.length > 0
      ? { left, top, right, bottom }
      : { left: 0, top: 0, right: 0, bottom: 0 },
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
  const resolved = new Map<string, TopologyEdgeLabel>()
  if (!Array.isArray(cables) || !Array.isArray(feeders)) return resolved

  const nodeOf = (id: string) => (id.length > 4 && id.startsWith('tap-') ? `building-${id.slice(4)}` : id)
  const byEnds = new Map<string, TopologyEdgeLabel>()
  for (const cable of cables) {
    if (!cable || typeof cable !== 'object' || !isNonEmptyString(cable.from) || !isNonEmptyString(cable.to)) {
      continue
    }
    const from = nodeOf(cable.from)
    const to = nodeOf(cable.to)
    if (from === to) continue
    for (const key of [`${from}>${to}`, `${to}>${from}`]) {
      if (!byEnds.has(key)) byEnds.set(key, cable)
    }
  }
  for (const feeder of feeders) {
    if (!feeder || typeof feeder.id !== 'string') continue
    const cable = byEnds.get(feeder.id)
    if (cable) resolved.set(feeder.id, cable)
  }
  return resolved
}

/**
 * Filter topology tree by criteria, returning an acyclic pruned copy.
 * Cycle-safe and O(N): runs iteratively over a BFS spanning view so deep chains,
 * cycles, and diamond DAGs cannot overflow the stack or blow up exponentially.
 */
export function filterTopologyTree(
  root: TopologyNode,
  filter: {
    lecId?: number | null
    voltageLevel?: string
    nodeType?: TopologyNodeType
  },
): TopologyNode {
  if (!root || typeof root !== 'object') return root
  const safeFilter = filter ?? {}
  const filterLecId =
    typeof safeFilter.lecId === 'number' && Number.isFinite(safeFilter.lecId)
      ? safeFilter.lecId
      : null

  function shouldInclude(node: TopologyNode): boolean {
    const metadata = node.metadata ?? {}
    if (safeFilter.nodeType && node.type !== safeFilter.nodeType) return false
    if (safeFilter.voltageLevel && metadata.voltage_level !== safeFilter.voltageLevel) return false
    if (filterLecId != null && node.type === 'building' && metadata.lec_id !== filterLecId) return false
    return true
  }

  const { order, spanningChildren } = buildSpanningTree(root)

  // Prune bottom-up in reverse BFS order in O(N).
  const pruned = new Map<TopologyNode, TopologyNode>()
  for (let i = order.length - 1; i >= 0; i -= 1) {
    const current = order[i]
    const filteredChildren: TopologyNode[] = []
    for (const child of spanningChildren.get(current) ?? []) {
      const prunedChild = pruned.get(child)
      if (prunedChild) filteredChildren.push(prunedChild)
    }

    if (shouldInclude(current) || filteredChildren.length > 0) {
      pruned.set(current, { ...current, children: filteredChildren })
    }
  }

  const filteredRoot = pruned.get(root)
  if (filteredRoot) return filteredRoot

  // No node matched: return an acyclic spanning copy of root rather than the raw reference.
  const spanningCopy = new Map<TopologyNode, TopologyNode>()
  for (let i = order.length - 1; i >= 0; i -= 1) {
    const current = order[i]
    const copiedChildren: TopologyNode[] = []
    for (const child of spanningChildren.get(current) ?? []) {
      const copiedChild = spanningCopy.get(child)
      if (copiedChild) copiedChildren.push(copiedChild)
    }
    spanningCopy.set(current, { ...current, children: copiedChildren })
  }

  return spanningCopy.get(root)!
}
