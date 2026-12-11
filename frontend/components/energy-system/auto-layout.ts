import type React from 'react'
import type { XYPosition } from '@xyflow/react'

export type AutoLayoutDirection = 'LR' | 'TB'

export interface SchematicAutoLayoutOptions {
  direction?: AutoLayoutDirection
  /** Minimum horizontal gap between adjacent tiers or nodes (px). */
  horizontalGap?: number
  /** Minimum vertical gap between adjacent nodes or tiers (px). */
  verticalGap?: number
  /** Top-left origin offset for the laid-out schematic. */
  origin?: XYPosition
}

export interface LayoutNodeLike {
  id: string
  type?: string
  position: XYPosition
  parentId?: string
  width?: number
  height?: number
  measured?: { width?: number; height?: number }
  style?: React.CSSProperties
  data?: Record<string, unknown>
}

export interface LayoutEdgeLike {
  id?: string
  source: string
  target: string
}

export interface SchematicAutoLayoutResult<T extends LayoutNodeLike = LayoutNodeLike> {
  nodes: T[]
  positions: Record<string, XYPosition>
  tiers: Record<number, string[]>
}

const DEFAULT_HORIZONTAL_GAP = 100
const DEFAULT_VERTICAL_GAP = 56
const GROUP_PADDING = 24

const TIER_0_TYPES = new Set(['gridNode', 'transformerNode'])
const TIER_1_TYPES = new Set(['busBarNode', 'feederNode', 'junctionNode', 'tapNode'])
const TIER_2_TYPES = new Set([
  'pvNode',
  'bessNode',
  'chpNode',
  'heatPumpNode',
  'boilerNode',
  'evChargerNode',
  'solarThermalNode',
  'thermalStorageNode',
])
const TIER_3_TYPES = new Set([
  'buildingNode',
  'lecNode',
  'electricityDemandNode',
  'heatDemandNode',
])

const TYPE_ORDER_WITHIN_TIER: Record<string, number> = {
  gridNode: 0,
  transformerNode: 1,
  busBarNode: 0,
  feederNode: 1,
  junctionNode: 2,
  tapNode: 3,
  pvNode: 0,
  bessNode: 1,
  chpNode: 2,
  heatPumpNode: 3,
  boilerNode: 4,
  evChargerNode: 5,
  solarThermalNode: 6,
  thermalStorageNode: 7,
  buildingNode: 0,
  lecNode: 1,
  electricityDemandNode: 2,
  heatDemandNode: 3,
}

const DEFAULT_DIMENSIONS: Record<string, { width: number; height: number }> = {
  gridNode: { width: 64, height: 64 },
  transformerNode: { width: 56, height: 92 },
  busBarNode: { width: 160, height: 24 },
  feederNode: { width: 204, height: 108 },
  junctionNode: { width: 24, height: 24 },
  tapNode: { width: 24, height: 24 },
  pvNode: { width: 204, height: 112 },
  bessNode: { width: 204, height: 118 },
  chpNode: { width: 204, height: 112 },
  heatPumpNode: { width: 204, height: 112 },
  boilerNode: { width: 204, height: 112 },
  evChargerNode: { width: 204, height: 112 },
  solarThermalNode: { width: 204, height: 112 },
  thermalStorageNode: { width: 204, height: 112 },
  buildingNode: { width: 112, height: 140 },
  lecNode: { width: 204, height: 112 },
  electricityDemandNode: { width: 204, height: 112 },
  heatDemandNode: { width: 204, height: 112 },
  zoneBoundaryNode: { width: 280, height: 220 },
}

function parseNumericSize(value: unknown): number | null {
  if (typeof value === 'number' && Number.isFinite(value) && value > 0) {
    return value
  }
  if (typeof value === 'string') {
    const parsed = Number.parseFloat(value)
    if (Number.isFinite(parsed) && parsed > 0) {
      return parsed
    }
  }
  return null
}

function resolveNodeType(node: LayoutNodeLike): string {
  if (typeof node.type === 'string' && node.type.length > 0) {
    return node.type
  }
  const kind = node.data?.kind
  return typeof kind === 'string' ? kind : ''
}

/**
 * Returns the energy-hierarchy tier for a schematic node type:
 * - Tier 0: External grid & transformers
 * - Tier 1: Distribution bus bars, feeders, junctions & taps
 * - Tier 2: Generation, conversion & storage assets
 * - Tier 3: Buildings, LECs & end-use demands
 * - Tier 4: Annotations / other nodes
 */
export function getSchematicNodeTier(nodeType?: string): number {
  if (!nodeType) return 4
  if (TIER_0_TYPES.has(nodeType)) return 0
  if (TIER_1_TYPES.has(nodeType)) return 1
  if (TIER_2_TYPES.has(nodeType)) return 2
  if (TIER_3_TYPES.has(nodeType)) return 3
  return 4
}

export function getSchematicNodeDimensions(node: LayoutNodeLike): { width: number; height: number } {
  const type = resolveNodeType(node)
  const fallback = DEFAULT_DIMENSIONS[type] ?? { width: 180, height: 100 }
  const width =
    parseNumericSize(node.measured?.width) ??
    parseNumericSize(node.width) ??
    parseNumericSize(node.style?.width) ??
    fallback.width
  const height =
    parseNumericSize(node.measured?.height) ??
    parseNumericSize(node.height) ??
    parseNumericSize(node.style?.height) ??
    fallback.height
  return { width, height }
}

/**
 * Computes a deterministic, non-overlapping hierarchical schematic layout.
 * Preserves relative child positions for grouped nodes and never mutates input arrays.
 */
export function computeSchematicAutoLayout<T extends LayoutNodeLike>(
  nodes: readonly T[],
  edges: readonly LayoutEdgeLike[] = [],
  options: SchematicAutoLayoutOptions = {},
): SchematicAutoLayoutResult<T> {
  const direction: AutoLayoutDirection = options.direction ?? 'LR'
  const horizontalGap = options.horizontalGap ?? DEFAULT_HORIZONTAL_GAP
  const verticalGap = options.verticalGap ?? DEFAULT_VERTICAL_GAP
  const originX = options.origin?.x ?? 0
  const originY = options.origin?.y ?? 0

  if (nodes.length === 0) {
    return { nodes: [], positions: {}, tiers: {} }
  }

  const nodeById = new Map<string, T>(nodes.map((node) => [node.id, node]))
  const childrenByParent = new Map<string, T[]>()
  const topLevelNodes: T[] = []

  for (const node of nodes) {
    if (node.parentId && nodeById.has(node.parentId)) {
      const siblings = childrenByParent.get(node.parentId) ?? []
      siblings.push(node)
      childrenByParent.set(node.parentId, siblings)
    } else {
      topLevelNodes.push(node)
    }
  }

  // Compute effective bounding dimensions for each top-level node (accounting for grouped children).
  const dimsById = new Map<string, { width: number; height: number }>()
  for (const node of topLevelNodes) {
    const base = getSchematicNodeDimensions(node)
    const children = childrenByParent.get(node.id)
    if (!children || children.length === 0) {
      dimsById.set(node.id, base)
      continue
    }

    let maxRight = base.width
    let maxBottom = base.height
    for (const child of children) {
      const childDims = getSchematicNodeDimensions(child)
      maxRight = Math.max(maxRight, child.position.x + childDims.width + GROUP_PADDING)
      maxBottom = Math.max(maxBottom, child.position.y + childDims.height + GROUP_PADDING)
    }
    dimsById.set(node.id, { width: maxRight, height: maxBottom })
  }

  // Group top-level nodes into hierarchical tiers.
  const tierGroups = new Map<number, T[]>()
  for (const node of topLevelNodes) {
    const tier = getSchematicNodeTier(resolveNodeType(node))
    const list = tierGroups.get(tier) ?? []
    list.push(node)
    tierGroups.set(tier, list)
  }

  // Build undirected adjacency among top-level nodes (mapping child endpoints to their parent).
  const rootIdOf = (id: string): string => {
    let current = id
    const visited = new Set<string>()
    while (!visited.has(current)) {
      visited.add(current)
      const parentId = nodeById.get(current)?.parentId
      if (!parentId || !nodeById.has(parentId)) break
      current = parentId
    }
    return current
  }

  const neighborsById = new Map<string, Set<string>>()
  for (const edge of edges) {
    const s = rootIdOf(edge.source)
    const t = rootIdOf(edge.target)
    if (s === t || !dimsById.has(s) || !dimsById.has(t)) continue
    if (!neighborsById.has(s)) neighborsById.set(s, new Set())
    if (!neighborsById.has(t)) neighborsById.set(t, new Set())
    neighborsById.get(s)?.add(t)
    neighborsById.get(t)?.add(s)
  }

  const sortedTierIndices = [...tierGroups.keys()].sort((a, b) => a - b)

  // Deterministic ordering within each tier: barycenter against previous tier's placed order,
  // then canonical type order, then lexicographical node id.
  const orderIndexById = new Map<string, number>()
  const orderedTiers = new Map<number, T[]>()

  for (const tierIdx of sortedTierIndices) {
    const group = [...(tierGroups.get(tierIdx) ?? [])]
    group.sort((a, b) => {
      const aBary = computeBarycenter(a.id, neighborsById, orderIndexById)
      const bBary = computeBarycenter(b.id, neighborsById, orderIndexById)
      if (aBary !== null && bBary !== null && aBary !== bBary) {
        return aBary - bBary
      }
      if (aBary !== null && bBary === null) return -1
      if (aBary === null && bBary !== null) return 1

      const aTypeOrder = TYPE_ORDER_WITHIN_TIER[resolveNodeType(a)] ?? 99
      const bTypeOrder = TYPE_ORDER_WITHIN_TIER[resolveNodeType(b)] ?? 99
      if (aTypeOrder !== bTypeOrder) {
        return aTypeOrder - bTypeOrder
      }

      return a.id.localeCompare(b.id)
    })

    group.forEach((node, idx) => orderIndexById.set(node.id, idx))
    orderedTiers.set(tierIdx, group)
  }

  // Compute cross-axis extents per tier so each tier can be cleanly centered.
  const positions: Record<string, XYPosition> = {}
  const tiers: Record<number, string[]> = {}

  if (direction === 'LR') {
    const tierHeights = new Map<number, number>()
    let maxTierHeight = 0

    for (const tierIdx of sortedTierIndices) {
      const group = orderedTiers.get(tierIdx) ?? []
      const totalH =
        group.reduce((sum, node) => sum + (dimsById.get(node.id)?.height ?? 100), 0) +
        Math.max(0, group.length - 1) * verticalGap
      tierHeights.set(tierIdx, totalH)
      maxTierHeight = Math.max(maxTierHeight, totalH)
    }

    let cursorX = originX
    for (const tierIdx of sortedTierIndices) {
      const group = orderedTiers.get(tierIdx) ?? []
      const tierWidth = group.reduce(
        (maxW, node) => Math.max(maxW, dimsById.get(node.id)?.width ?? 180),
        0,
      )
      const tierHeight = tierHeights.get(tierIdx) ?? 0
      let cursorY = originY + Math.round((maxTierHeight - tierHeight) / 2)

      tiers[tierIdx] = group.map((n) => n.id)

      for (const node of group) {
        const dims = dimsById.get(node.id) ?? { width: 180, height: 100 }
        // Center narrower nodes horizontally within the tier's column without ever exceeding tierWidth.
        const centeredX = cursorX + Math.round((tierWidth - dims.width) / 2)
        positions[node.id] = { x: centeredX, y: cursorY }
        cursorY += dims.height + verticalGap
      }

      cursorX += tierWidth + horizontalGap
    }
  } else {
    // Top-to-bottom ('TB') layout: tiers advance along Y, nodes spread along X.
    const tierWidths = new Map<number, number>()
    let maxTierWidth = 0

    for (const tierIdx of sortedTierIndices) {
      const group = orderedTiers.get(tierIdx) ?? []
      const totalW =
        group.reduce((sum, node) => sum + (dimsById.get(node.id)?.width ?? 180), 0) +
        Math.max(0, group.length - 1) * horizontalGap
      tierWidths.set(tierIdx, totalW)
      maxTierWidth = Math.max(maxTierWidth, totalW)
    }

    let cursorY = originY
    for (const tierIdx of sortedTierIndices) {
      const group = orderedTiers.get(tierIdx) ?? []
      const tierHeight = group.reduce(
        (maxH, node) => Math.max(maxH, dimsById.get(node.id)?.height ?? 100),
        0,
      )
      const tierWidth = tierWidths.get(tierIdx) ?? 0
      let cursorX = originX + Math.round((maxTierWidth - tierWidth) / 2)

      tiers[tierIdx] = group.map((n) => n.id)

      for (const node of group) {
        const dims = dimsById.get(node.id) ?? { width: 180, height: 100 }
        const centeredY = cursorY + Math.round((tierHeight - dims.height) / 2)
        positions[node.id] = { x: cursorX, y: centeredY }
        cursorX += dims.width + horizontalGap
      }

      cursorY += tierHeight + verticalGap
    }
  }

  // Preserve exact relative positions for grouped child nodes (cloned so inputs remain untouched).
  for (const node of nodes) {
    if (!positions[node.id]) {
      positions[node.id] = { x: node.position.x, y: node.position.y }
    }
  }

  const nextNodes = nodes.map((node) => ({
    ...node,
    position: { ...positions[node.id] },
  }))

  return {
    nodes: nextNodes,
    positions,
    tiers,
  }
}

function computeBarycenter(
  nodeId: string,
  neighborsById: Map<string, Set<string>>,
  orderIndexById: Map<string, number>,
): number | null {
  const neighbors = neighborsById.get(nodeId)
  if (!neighbors || neighbors.size === 0) return null

  let sum = 0
  let count = 0
  for (const neighborId of neighbors) {
    const idx = orderIndexById.get(neighborId)
    if (idx !== undefined) {
      sum += idx
      count += 1
    }
  }

  return count > 0 ? sum / count : null
}
