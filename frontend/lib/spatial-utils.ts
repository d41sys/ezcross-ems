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
  const dx = pos2.x - pos1.x
  const dy = pos2.y - pos1.y
  const gridDistance = Math.sqrt(dx * dx + dy * dy)
  return gridDistance * gridScaleMeters
}

/**
 * Format distance for display
 * @param meters Distance in meters
 * @returns Formatted string (e.g., "150m" or "1.50km")
 */
export function formatDistance(meters: number): string {
  if (meters < 1000) {
    return `${Math.round(meters)}m`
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

  return {
    ...edge,
    distance_meters: distance,
  }
}
