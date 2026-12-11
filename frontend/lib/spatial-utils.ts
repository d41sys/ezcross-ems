import type { GridCanvasPosition, GridCanvasCustomEdge } from './environment-metadata'

/**
 * Calculate Euclidean distance between two positions
 * @param pos1 First position
 * @param pos2 Second position
 * @param gridScaleMeters Meters per grid unit (default 10)
 * @returns Distance in meters
 */
export function calculateDistance(
  pos1: GridCanvasPosition,
  pos2: GridCanvasPosition,
  gridScaleMeters: number = 10
): number {
  if (
    !Number.isFinite(pos1.x) ||
    !Number.isFinite(pos1.y) ||
    !Number.isFinite(pos2.x) ||
    !Number.isFinite(pos2.y) ||
    !Number.isFinite(gridScaleMeters) ||
    gridScaleMeters < 0
  ) {
    return Number.NaN
  }
  const dx = pos2.x - pos1.x
  const dy = pos2.y - pos1.y
  const gridDistance = Math.hypot(dx, dy)
  return gridDistance * gridScaleMeters
}

/**
 * Format distance for display
 * @param meters Distance in meters
 * @returns Formatted string (e.g., "150m" or "1.50km")
 */
export function formatDistance(meters: number): string {
  if (!Number.isFinite(meters) || meters < 0) {
    return '0m'
  }
  const roundedMeters = Math.round(meters)
  if (roundedMeters < 1000) {
    return `${roundedMeters}m`
  }
  return `${(meters / 1000).toFixed(2)}km`
}

/**
 * Calculate distance for an edge between two nodes
 * @param edge The edge to calculate distance for
 * @param nodePositions Map of node positions
 * @param gridScaleMeters Meters per grid unit
 * @returns Edge with distance_meters populated
 */
export function calculateEdgeDistance(
  edge: GridCanvasCustomEdge,
  nodePositions: Record<string, GridCanvasPosition>,
  gridScaleMeters: number = 10
): GridCanvasCustomEdge {
  const sourcePos = nodePositions[edge.source]
  const targetPos = nodePositions[edge.target]

  if (!sourcePos || !targetPos) {
    return edge
  }

  const distance = calculateDistance(sourcePos, targetPos, gridScaleMeters)
  if (!Number.isFinite(distance)) {
    return edge
  }

  return {
    ...edge,
    distance_meters: distance,
  }
}
