import type { GridCanvasCustomEdge, GridCanvasPosition } from '@/types/environment-metadata'
import { calculateDistance } from './spatial-utils'

type XYPosition = { x: number; y: number }

const DEFAULT_GRID_SPACING = 120

function hasFinitePosition(pos: GridCanvasPosition | undefined): pos is GridCanvasPosition {
  return pos !== undefined && Number.isFinite(pos.x) && Number.isFinite(pos.y)
}

function deduplicateIds(nodeIds: string[]): string[] {
  return Array.from(new Set(nodeIds))
}

/**
 * Connect nodes in a chain (sorted left-to-right by X position).
 * Returns edges for consecutive pairs: A→B→C→D.
 */
export function connectInChain(
  nodeIds: string[],
  positions: Record<string, GridCanvasPosition>,
  gridScale: number = 10,
): GridCanvasCustomEdge[] {
  const uniqueIds = deduplicateIds(nodeIds)
  if (uniqueIds.length < 2) return []

  const sorted = [...uniqueIds].sort((a, b) => {
    const posA = positions[a]
    const posB = positions[b]
    const validA = hasFinitePosition(posA)
    const validB = hasFinitePosition(posB)
    if (!validA && !validB) return 0
    if (!validA) return 1
    if (!validB) return -1
    return posA.x - posB.x || posA.y - posB.y
  })

  const edges: GridCanvasCustomEdge[] = []
  for (let i = 0; i < sorted.length - 1; i++) {
    const source = sorted[i]
    const target = sorted[i + 1]
    const sourcePos = positions[source]
    const targetPos = positions[target]
    const rawDist = sourcePos && targetPos
      ? calculateDistance(sourcePos, targetPos, gridScale)
      : Number.NaN
    const dist = Number.isFinite(rawDist) ? rawDist : undefined

    edges.push({
      id: `custom-${source}-${target}`,
      source,
      sourceHandle: 'bottom',
      target,
      targetHandle: 'top',
      distance_meters: dist,
    })
  }

  return edges
}

/**
 * Arrange nodes in an N×M grid pattern around their centroid.
 */
export function arrangeInGrid(
  nodeIds: string[],
  positions: Record<string, GridCanvasPosition>,
  spacing: number = DEFAULT_GRID_SPACING,
): Record<string, XYPosition> {
  const uniqueIds = deduplicateIds(nodeIds)
  if (uniqueIds.length === 0) return {}

  let cx = 0
  let cy = 0
  let count = 0
  for (const id of uniqueIds) {
    const pos = positions[id]
    if (hasFinitePosition(pos)) {
      cx += pos.x
      cy += pos.y
      count++
    }
  }
  if (count === 0) return {}
  cx /= count
  cy /= count

  const safeSpacing = Number.isFinite(spacing) && spacing >= 0 ? spacing : DEFAULT_GRID_SPACING
  const cols = Math.ceil(Math.sqrt(uniqueIds.length))
  const rows = Math.ceil(uniqueIds.length / cols)
  const offsetX = cx - ((cols - 1) * safeSpacing) / 2
  const offsetY = cy - ((rows - 1) * safeSpacing) / 2

  const result: Record<string, XYPosition> = {}
  uniqueIds.forEach((id, i) => {
    const col = i % cols
    const row = Math.floor(i / cols)
    result[id] = { x: offsetX + col * safeSpacing, y: offsetY + row * safeSpacing }
  })

  return result
}

/**
 * Distribute nodes evenly along their dominant axis.
 */
export function distributeEvenly(
  nodeIds: string[],
  positions: Record<string, GridCanvasPosition>,
): Record<string, XYPosition> {
  const uniqueIds = deduplicateIds(nodeIds)
  if (uniqueIds.length < 3) return {}

  const validIds = uniqueIds.filter((id) => hasFinitePosition(positions[id]))
  if (validIds.length < 3) return {}

  const xs = validIds.map((id) => positions[id].x)
  const ys = validIds.map((id) => positions[id].y)
  const xSpread = Math.max(...xs) - Math.min(...xs)
  const ySpread = Math.max(...ys) - Math.min(...ys)
  const isHorizontal = xSpread >= ySpread

  const sorted = [...validIds].sort((a, b) => {
    const posA = positions[a]
    const posB = positions[b]
    return isHorizontal ? posA.x - posB.x : posA.y - posB.y
  })

  const first = positions[sorted[0]]
  const last = positions[sorted[sorted.length - 1]]
  const totalSpan = isHorizontal ? last.x - first.x : last.y - first.y
  const step = totalSpan / (sorted.length - 1)

  const result: Record<string, XYPosition> = {}
  sorted.forEach((id, i) => {
    const pos = positions[id]
    if (isHorizontal) {
      result[id] = { x: first.x + i * step, y: pos.y }
    } else {
      result[id] = { x: pos.x, y: first.y + i * step }
    }
  })

  return result
}
