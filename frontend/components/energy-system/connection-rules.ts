import type { EnergyCarrier } from './edges/connection-layer'

export type SchematicConnectionCode =
  | 'INCOMPLETE_CONNECTION'
  | 'SELF_CONNECTION'
  | 'UNKNOWN_NODE'
  | 'STRUCTURAL_NODE'
  | 'SINK_TO_SINK'
  | 'CARRIER_MISMATCH'
  | 'DUPLICATE_CONNECTION'

export type SchematicConnectionValidation =
  | { valid: true; carrier: EnergyCarrier }
  | { valid: false; code: SchematicConnectionCode; reason: string }

export interface ConnectionNodeLike {
  id: string
  type?: string
  data?: Record<string, unknown>
}

export interface ConnectionEdgeLike {
  id?: string
  source: string
  target: string
  sourceHandle?: string | null
  targetHandle?: string | null
  data?: Record<string, unknown>
}

export interface ConnectionInput {
  source?: string | null
  target?: string | null
  sourceHandle?: string | null
  targetHandle?: string | null
}

type BaseCarrier = 'electricity' | 'heat'

type NodeDomainRole = 'electrical' | 'thermal' | 'multi-energy' | 'structural'

const PURE_ELECTRICAL_NODE_TYPES = new Set<string>([
  'pvNode',
  'bessNode',
  'gridNode',
  'transformerNode',
  'busBarNode',
  'feederNode',
  'electricityDemandNode',
  'evChargerNode',
  'tapNode',
  'junctionNode',
])

const PURE_THERMAL_NODE_TYPES = new Set<string>([
  'boilerNode',
  'heatDemandNode',
  'solarThermalNode',
  'thermalStorageNode',
])

const SECTOR_COUPLING_NODE_TYPES = new Set<string>([
  'heatPumpNode',
  'chpNode',
  'buildingNode',
  'lecNode',
])

const STRUCTURAL_NODE_TYPES = new Set<string>([
  'zoneBoundaryNode',
  'textNoteNode',
  'highlightNode',
])

const DEMAND_SINK_NODE_TYPES = new Set<string>([
  'electricityDemandNode',
  'heatDemandNode',
])

function resolveNodeKind(node: ConnectionNodeLike): string {
  if (typeof node.type === 'string' && node.type.length > 0) {
    return node.type
  }
  const dataKind = node.data?.kind
  if (typeof dataKind === 'string' && dataKind.length > 0) {
    return dataKind
  }
  return ''
}

function resolveNodeLabel(node: ConnectionNodeLike): string {
  const label = node.data?.label
  if (typeof label === 'string' && label.trim().length > 0) {
    return label.trim()
  }
  return node.id
}

/**
 * Classifies a schematic node into its physical energy-carrier role.
 * Bus bars and junctions default to electrical unless explicitly tagged `data.carrier === 'heat'`.
 */
export function getSchematicNodeRole(node: ConnectionNodeLike): NodeDomainRole {
  const kind = resolveNodeKind(node)

  if (STRUCTURAL_NODE_TYPES.has(kind)) {
    return 'structural'
  }

  if (kind === 'busBarNode' || kind === 'junctionNode') {
    const explicitCarrier = node.data?.carrier
    if (explicitCarrier === 'heat' || explicitCarrier === 'heat-conductor') {
      return 'thermal'
    }
    return 'electrical'
  }

  if (PURE_THERMAL_NODE_TYPES.has(kind)) {
    return 'thermal'
  }

  if (SECTOR_COUPLING_NODE_TYPES.has(kind)) {
    return 'multi-energy'
  }

  if (PURE_ELECTRICAL_NODE_TYPES.has(kind)) {
    return 'electrical'
  }

  return 'electrical'
}

function getHandleCarrier(handleId?: string | null): BaseCarrier | null {
  if (!handleId) return null
  const normalized = handleId.toLowerCase()
  if (normalized.includes('heat') || normalized.includes('thermal')) {
    return 'heat'
  }
  if (normalized.includes('elec')) {
    return 'electricity'
  }
  return null
}

export function getSupportedCarriers(
  node: ConnectionNodeLike,
  handleId?: string | null,
): Set<BaseCarrier> {
  const role = getSchematicNodeRole(node)
  if (role === 'structural') {
    return new Set()
  }

  const nodeCarriers = new Set<BaseCarrier>(
    role === 'multi-energy'
      ? ['electricity', 'heat']
      : role === 'thermal'
        ? ['heat']
        : ['electricity'],
  )

  const handleCarrier = getHandleCarrier(handleId)
  if (!handleCarrier) {
    return nodeCarriers
  }

  if (!nodeCarriers.has(handleCarrier)) {
    return new Set()
  }

  return new Set<BaseCarrier>([handleCarrier])
}

export function normalizeEdgeCarrier(
  edge: ConnectionEdgeLike,
  nodeById: Map<string, ConnectionNodeLike>,
): BaseCarrier {
  const dataCarrier = edge.data?.carrier
  if (dataCarrier === 'heat' || dataCarrier === 'heat-conductor') {
    return 'heat'
  }
  if (dataCarrier === 'electricity') {
    return 'electricity'
  }

  // Generic `'conductor'` (used by custom edges) and omitted carriers are ambiguous —
  // infer from explicit handles or thermal node roles before defaulting to electricity.
  const handleCarrier = getHandleCarrier(edge.sourceHandle) ?? getHandleCarrier(edge.targetHandle)
  if (handleCarrier) {
    return handleCarrier
  }

  const sourceNode = nodeById.get(edge.source)
  const targetNode = nodeById.get(edge.target)
  if (
    (sourceNode && getSchematicNodeRole(sourceNode) === 'thermal') ||
    (targetNode && getSchematicNodeRole(targetNode) === 'thermal')
  ) {
    return 'heat'
  }

  return 'electricity'
}

/**
 * Pure validator enforcing physical and topological schematic connection rules.
 * Used both live during dragging (`isValidConnection`) and on drop (`onConnect`).
 */
export function validateSchematicConnection(
  connection: ConnectionInput,
  nodes: readonly ConnectionNodeLike[],
  edges: readonly ConnectionEdgeLike[],
): SchematicConnectionValidation {
  const { source, target, sourceHandle, targetHandle } = connection

  if (!source || !target) {
    return {
      valid: false,
      code: 'INCOMPLETE_CONNECTION',
      reason: 'Connection must specify both a source and a target node.',
    }
  }

  if (source === target) {
    return {
      valid: false,
      code: 'SELF_CONNECTION',
      reason: 'A node cannot be connected to itself.',
    }
  }

  const nodeById = new Map<string, ConnectionNodeLike>(nodes.map((node) => [node.id, node]))
  const sourceNode = nodeById.get(source)
  const targetNode = nodeById.get(target)

  if (!sourceNode || !targetNode) {
    return {
      valid: false,
      code: 'UNKNOWN_NODE',
      reason: 'Cannot connect because one of the nodes is missing from the diagram.',
    }
  }

  const sourceRole = getSchematicNodeRole(sourceNode)
  const targetRole = getSchematicNodeRole(targetNode)
  const sourceLabel = resolveNodeLabel(sourceNode)
  const targetLabel = resolveNodeLabel(targetNode)

  if (sourceRole === 'structural' || targetRole === 'structural') {
    const structuralLabel = sourceRole === 'structural' ? sourceLabel : targetLabel
    return {
      valid: false,
      code: 'STRUCTURAL_NODE',
      reason: `"${structuralLabel}" is a structural zone or annotation and cannot carry an energy connection.`,
    }
  }

  const sourceCarriers = getSupportedCarriers(sourceNode, sourceHandle)
  const targetCarriers = getSupportedCarriers(targetNode, targetHandle)
  const sharedCarriers: BaseCarrier[] = []
  for (const carrier of sourceCarriers) {
    if (targetCarriers.has(carrier)) {
      sharedCarriers.push(carrier)
    }
  }

  if (sharedCarriers.length === 0) {
    const sourceHandleCarrier = getHandleCarrier(sourceHandle)
    const targetHandleCarrier = getHandleCarrier(targetHandle)
    if (sourceHandleCarrier && targetHandleCarrier && sourceHandleCarrier !== targetHandleCarrier) {
      return {
        valid: false,
        code: 'CARRIER_MISMATCH',
        reason: `Cannot connect ${sourceHandleCarrier} port on "${sourceLabel}" to ${targetHandleCarrier} port on "${targetLabel}".`,
      }
    }

    const sourceKindDesc = sourceHandleCarrier ?? (sourceRole === 'thermal' ? 'thermal' : 'electrical')
    const targetKindDesc = targetHandleCarrier ?? (targetRole === 'thermal' ? 'thermal' : 'electrical')
    return {
      valid: false,
      code: 'CARRIER_MISMATCH',
      reason: `Cannot connect ${sourceKindDesc} node "${sourceLabel}" directly to ${targetKindDesc} node "${targetLabel}". Use a sector-coupling asset such as a heat pump or CHP.`,
    }
  }

  const sourceKind = resolveNodeKind(sourceNode)
  const targetKind = resolveNodeKind(targetNode)
  if (DEMAND_SINK_NODE_TYPES.has(sourceKind) && DEMAND_SINK_NODE_TYPES.has(targetKind)) {
    return {
      valid: false,
      code: 'SINK_TO_SINK',
      reason: `Cannot connect demand sink "${sourceLabel}" directly to demand sink "${targetLabel}".`,
    }
  }

  const resolvedCarrier: BaseCarrier =
    sharedCarriers.length === 1 ? sharedCarriers[0] : 'electricity'

  const hasDuplicate = edges.some((edge) => {
    const samePair =
      (edge.source === source && edge.target === target) ||
      (edge.source === target && edge.target === source)
    if (!samePair) return false

    const existingCarrier = normalizeEdgeCarrier(edge, nodeById)
    return existingCarrier === resolvedCarrier
  })

  if (hasDuplicate) {
    return {
      valid: false,
      code: 'DUPLICATE_CONNECTION',
      reason: `"${sourceLabel}" and "${targetLabel}" are already connected on the ${resolvedCarrier} carrier.`,
    }
  }

  return {
    valid: true,
    carrier: resolvedCarrier,
  }
}
