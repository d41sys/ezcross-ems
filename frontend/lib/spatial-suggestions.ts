import type { GridCanvasState } from '@/types/environment-metadata'
import { calculateDistance, formatDistance } from './spatial-utils'

export interface Suggestion {
  id: string
  type: 'connection' | 'warning' | 'validation'
  severity: 'info' | 'warning' | 'error'
  title: string
  description: string
  nodeIds: string[]
  action?: { label: string; type: 'connect'; sourceId: string; targetId: string }
}

interface BuildingInfo {
  id: number
  name: string
}

/**
 * Generate spatial suggestions by analyzing the canvas layout.
 * Runs purely client-side — no API calls needed.
 */
export function generateSuggestions(
  buildings: BuildingInfo[],
  gridCanvasState: GridCanvasState,
  dismissedIds: string[] = [],
): Suggestion[] {
  const suggestions: Suggestion[] = []
  const dismissed = new Set(dismissedIds)

  const allPositions = {
    ...gridCanvasState.buildingNodePositions,
    ...gridCanvasState.nodePositions,
  }
  const gridScale = gridCanvasState.grid_scale_meters || 10
  const edges = gridCanvasState.customEdges

  // Build adjacency set for quick lookup
  const connectedPairs = new Set<string>()
  for (const edge of edges) {
    connectedPairs.add(`${edge.source}|${edge.target}`)
    connectedPairs.add(`${edge.target}|${edge.source}`)
  }

  // 1. Nearby unconnected buildings (< 100m apart, no edge)
  for (let i = 0; i < buildings.length; i++) {
    for (let j = i + 1; j < buildings.length; j++) {
      const a = buildings[i]
      const b = buildings[j]
      const aId = `building-${a.id}`
      const bId = `building-${b.id}`
      const aPos = allPositions[aId]
      const bPos = allPositions[bId]
      if (!aPos || !bPos) continue
      if (connectedPairs.has(`${aId}|${bId}`)) continue

      const dist = calculateDistance(aPos, bPos, gridScale)
      if (dist > 100) continue

      const id = `connect-${a.id}-${b.id}`
      if (dismissed.has(id)) continue

      suggestions.push({
        id,
        type: 'connection',
        severity: 'info',
        title: `Connect nearby buildings`,
        description: `${a.name} and ${b.name} are ${formatDistance(dist)} apart`,
        nodeIds: [aId, bId],
        action: { label: 'Connect', type: 'connect', sourceId: aId, targetId: bId },
      })
    }
  }

  // 2. Long cable warnings (> 300m)
  for (const edge of edges) {
    const dist = edge.distance_meters
    if (!dist || dist <= 300) continue

    const id = `long-cable-${edge.id}`
    if (dismissed.has(id)) continue

    suggestions.push({
      id,
      type: 'warning',
      severity: 'warning',
      title: `Long cable route`,
      description: `${formatDistance(dist)} — consider an intermediate transformer`,
      nodeIds: [edge.source, edge.target],
    })
  }

  // 3. Islanded buildings (no connections at all)
  const connectedNodes = new Set<string>()
  for (const edge of edges) {
    connectedNodes.add(edge.source)
    connectedNodes.add(edge.target)
  }

  for (const building of buildings) {
    const nodeId = `building-${building.id}`
    if (connectedNodes.has(nodeId)) continue

    const id = `islanded-${building.id}`
    if (dismissed.has(id)) continue

    suggestions.push({
      id,
      type: 'validation',
      severity: 'error',
      title: `Building not connected`,
      description: `${building.name} has no connections to the network`,
      nodeIds: [nodeId],
    })
  }

  // Sort: errors first, then warnings, then info
  const severityOrder = { error: 0, warning: 1, info: 2 }
  suggestions.sort((a, b) => severityOrder[a.severity] - severityOrder[b.severity])

  return suggestions
}
