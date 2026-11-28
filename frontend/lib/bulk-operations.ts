import type { GridCanvasCustomEdge, GridCanvasPosition } from '@/types/environment-metadata'
import { calculateDistance } from './spatial-utils'

type XYPosition = { x: number; y: number }

/**
 * Connect nodes in a chain (sorted left-to-right by X position).
 * Returns edges for consecutive pairs: A→B→C→D.
 */
export function connectInChain(
  nodeIds: string[],
  positions: Record<string, GridCanvasPosition>,
  gridScale: number = 10,
): GridCanvasCustomEdge[] {
  if (nodeIds.length < 2) return []

  const sorted = [...nodeIds].sort((a, b) => {
    const posA = positions[a]
    const posB = positions[b]
    if (!posA || !posB) return 0
    return posA.x - posB.x
  })

  const edges: GridCanvasCustomEdge[] = []
  for (let i = 0; i < sorted.length - 1; i++) {
    const source = sorted[i]
    const target = sorted[i + 1]
    const sourcePos = positions[source]
    const targetPos = positions[target]
    const dist = sourcePos && targetPos
      ? calculateDistance(sourcePos, targetPos, gridScale)
      : undefined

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
  spacing: number = 120,
): Record<string, XYPosition> {
  if (nodeIds.length === 0) return {}

  let cx = 0, cy = 0, count = 0
  for (const id of nodeIds) {
    const pos = positions[id]
    if (pos) { cx += pos.x; cy += pos.y; count++ }
  }
  if (count === 0) return {}
  cx /= count
  cy /= count

  const cols = Math.ceil(Math.sqrt(nodeIds.length))
  const rows = Math.ceil(nodeIds.length / cols)
  const offsetX = cx - ((cols - 1) * spacing) / 2
  const offsetY = cy - ((rows - 1) * spacing) / 2

  const result: Record<string, XYPosition> = {}
  nodeIds.forEach((id, i) => {
    const col = i % cols
    const row = Math.floor(i / cols)
    result[id] = { x: offsetX + col * spacing, y: offsetY + row * spacing }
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
  if (nodeIds.length < 3) return {}

  const validIds = nodeIds.filter((id) => positions[id])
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
