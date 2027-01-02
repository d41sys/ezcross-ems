'use client'

import { useCallback } from 'react'
import type { XYPosition } from '@xyflow/react'
import { createBuilding, setBuildingParameters, updateBuilding, type Building, type Environment } from '@/lib/api'
import { reverseGeocode } from '@/lib/api/site-map'
import type {
  GridCanvasCustomEdge,
  GridCanvasNodeSize,
  GridCanvasState,
} from '@/lib/environment-metadata'
import { arrangeInGrid, distributeEvenly } from '@/lib/bulk-operations'
import { calculateDistance } from '@/lib/spatial-utils'
import { buildGridCanvasPositions } from '@/components/energy-system/flow-builders'

interface GridCanvasArgs {
  token: string
  env: Environment | null
  buildings: Building[]
  gridCanvasState: GridCanvasState | null
  commitGridCanvasUpdate: (updater: (prev: GridCanvasState) => GridCanvasState) => void
  setBuildings: React.Dispatch<React.SetStateAction<Building[]>>
  setSelectedNodeId: (id: string | null) => void
  closeNodeMenu: () => void
  onError: (message: string) => void
}

const DEFAULT_GRID_SCALE_METERS = 10

/**
 * Normalizes and merges `buildingNodePositions` and `nodePositions` into a single
 * node-ID-keyed position map for undo/redo snapshots without mutating canvas state.
 */
export function snapshotGridPositions(
  state: Pick<GridCanvasState, 'buildingNodePositions' | 'nodePositions'>,
): Record<string, XYPosition> {
  const snapshot: Record<string, XYPosition> = {}
  for (const [bldgId, pos] of Object.entries(state.buildingNodePositions)) {
    const key = bldgId.startsWith('building-') ? bldgId : `building-${bldgId}`
    snapshot[key] = { x: pos.x, y: pos.y }
  }
  for (const [nodeId, pos] of Object.entries(state.nodePositions)) {
    snapshot[nodeId] = { x: pos.x, y: pos.y }
  }
  return snapshot
}

/** Where every node is drawn: where the user put it, or where the layout places it. */
export function drawnPositions(buildings: Building[], state: GridCanvasState): Record<string, XYPosition> {
  return { ...state.nodePositions, ...buildGridCanvasPositions(buildings, state) }
}

/**
 * All grid-canvas mutations: node positions/sizes, custom edges, node deletion
 * flags, nearby-connection helpers, layout reset, and node drops. Building
 * connection side-effects (marking on-grid) are handled here too.
 */
export function useGridCanvas({
  token,
  env,
  buildings,
  gridCanvasState,
  commitGridCanvasUpdate,
  setBuildings,
  setSelectedNodeId,
  closeNodeMenu,
  onError,
}: GridCanvasArgs) {
  const handleNodePositionChange = useCallback(
    (positions: Record<string, { x: number; y: number }>) => {
      const buildingNodePositions = Object.fromEntries(
        Object.entries(positions).flatMap(([nodeId, position]) => {
          if (!nodeId.startsWith('building-')) return []
          return [[nodeId.slice('building-'.length), position]]
        }),
      )
      commitGridCanvasUpdate((prev) => ({
        ...prev,
        buildingNodePositions,
        nodePositions: positions,
      }))
    },
    [commitGridCanvasUpdate],
  )

  const handleNodeSizeChange = useCallback(
    (sizes: Record<string, GridCanvasNodeSize>) => {
      commitGridCanvasUpdate((prev) => ({
        ...prev,
        nodeSizes: { ...prev.nodeSizes, ...sizes },
      }))
    },
    [commitGridCanvasUpdate],
  )

  const handleCustomEdgeCreate = useCallback(
    (edge: GridCanvasCustomEdge) => {
      commitGridCanvasUpdate((prev) => ({
        ...prev,
        customEdges: [...prev.customEdges.filter((existing) => existing.id !== edge.id), edge],
      }))

      // When a building gets connected, mark it as on-grid.
      const buildingNodeIds = [edge.source, edge.target].filter((id) => id.startsWith('building-'))
      for (const nodeId of buildingNodeIds) {
        const buildingId = Number(nodeId.replace('building-', ''))
        const building = buildings.find((b) => b.id === buildingId)
        if (building && !building.connected_to_network) {
          updateBuilding(token, buildingId, { connected_to_network: true })
            .then((updated) => {
              setBuildings((prev) => prev.map((b) => (b.id === buildingId ? updated : b)))
            })
            .catch(() => onError('Could not update building connection status.'))
        }
      }
    },
    [buildings, commitGridCanvasUpdate, onError, setBuildings, token],
  )

  const handleCustomEdgeDelete = useCallback(
    (edgeIds: string[]) => {
      const deletedCustomIds = new Set(edgeIds.filter((id) => id.startsWith('custom-')))
      const deletedBackboneIds = edgeIds.filter((id) => !id.startsWith('custom-'))
      commitGridCanvasUpdate((prev) => ({
        ...prev,
        customEdges: prev.customEdges.filter((edge) => !deletedCustomIds.has(edge.id)),
        deletedEdgeIds: [
          ...prev.deletedEdgeIds.filter((id) => !deletedBackboneIds.includes(id)),
          ...deletedBackboneIds,
        ],
      }))
    },
    [commitGridCanvasUpdate],
  )

  const handleNodesDelete = useCallback(
    (nodeIds: string[]) => {
      commitGridCanvasUpdate((prev) => ({
        ...prev,
        deletedNodeIds: [...prev.deletedNodeIds.filter((id) => !nodeIds.includes(id)), ...nodeIds],
      }))
    },
    [commitGridCanvasUpdate],
  )

  const handleConnectNearby = useCallback(
    (nodeId: string) => {
      if (!gridCanvasState) return
      const allPositions = drawnPositions(buildings, gridCanvasState)
      const sourcePos = allPositions[nodeId]
      if (!sourcePos) return

      const gridScale = gridCanvasState.grid_scale_meters || DEFAULT_GRID_SCALE_METERS
      const connectedTargets = new Set(
        gridCanvasState.customEdges
          .filter((e) => e.source === nodeId || e.target === nodeId)
          .map((e) => (e.source === nodeId ? e.target : e.source)),
      )

      let nearestId: string | null = null
      let nearestDist = Infinity
      for (const building of buildings) {
        const candidateId = `building-${building.id}`
        if (candidateId === nodeId || connectedTargets.has(candidateId)) continue
        const candidatePos = allPositions[candidateId]
        if (!candidatePos) continue
        const dist = calculateDistance(sourcePos, candidatePos, gridScale)
        if (dist < nearestDist) {
          nearestDist = dist
          nearestId = candidateId
        }
      }

      if (!nearestId) {
        closeNodeMenu()
        return
      }

      handleCustomEdgeCreate({
        id: `custom-${nodeId}-${nearestId}`,
        source: nodeId,
        sourceHandle: 'bottom',
        target: nearestId,
        targetHandle: 'top',
        distance_meters: nearestDist,
      })
      closeNodeMenu()
    },
    [buildings, closeNodeMenu, gridCanvasState, handleCustomEdgeCreate],
  )

  const handleConnectToNode = useCallback(
    (sourceId: string, targetId: string) => {
      if (!gridCanvasState) return
      const allPositions = drawnPositions(buildings, gridCanvasState)
      const sourcePos = allPositions[sourceId]
      const targetPos = allPositions[targetId]
      const gridScale = gridCanvasState.grid_scale_meters || DEFAULT_GRID_SCALE_METERS
      const dist = sourcePos && targetPos ? calculateDistance(sourcePos, targetPos, gridScale) : undefined

      handleCustomEdgeCreate({
        id: `custom-${sourceId}-${targetId}`,
        source: sourceId,
        sourceHandle: 'bottom',
        target: targetId,
        targetHandle: 'top',
        distance_meters: dist,
      })
      closeNodeMenu()
    },
    [buildings, closeNodeMenu, gridCanvasState, handleCustomEdgeCreate],
  )

  const handleOrganizeGrid = useCallback(() => {
    // Clear manual positions so the tidy auto-layout takes over; keep custom edges.
    commitGridCanvasUpdate((prev) => ({
      ...prev,
      buildingNodePositions: {},
      nodePositions: {},
      nodeSizes: {},
    }))
    closeNodeMenu()
  }, [closeNodeMenu, commitGridCanvasUpdate])

  const handleApplyAutoLayout = useCallback(
    (positions: Record<string, XYPosition>) => {
      handleNodePositionChange(positions)
      closeNodeMenu()
    },
    [closeNodeMenu, handleNodePositionChange],
  )

  /** Lines the selected nodes up. The other nodes keep the place they are drawn at. */
  const handleArrangeNodes = useCallback(
    (nodeIds: string[], action: 'arrange-grid' | 'distribute') => {
      if (!gridCanvasState) return
      const positions = drawnPositions(buildings, gridCanvasState)
      const arranged = action === 'arrange-grid' ? arrangeInGrid(nodeIds, positions) : distributeEvenly(nodeIds, positions)
      handleNodePositionChange({ ...positions, ...arranged })
    },
    [buildings, gridCanvasState, handleNodePositionChange],
  )

  const handleAddBuildingAtPosition = useCallback(
    async (position: XYPosition) => {
      if (!env) return
      try {
        const newBuilding = await createBuilding(token, env.id, {
          name: `Building ${buildings.length + 1}`,
          building_type: 'RESIDENTIAL',
          floor_area_m2: 100,
          connected_to_network: true,
        })
        setBuildings((prev) => [...prev, newBuilding])
        commitGridCanvasUpdate((prev) => ({
          ...prev,
          buildingNodePositions: {
            ...prev.buildingNodePositions,
            [`building-${newBuilding.id}`]: position,
          },
        }))
        setSelectedNodeId(`building-${newBuilding.id}`)
      } catch {
        onError('Could not create building. Please try again.')
      }
    },
    [buildings.length, commitGridCanvasUpdate, env, onError, setBuildings, setSelectedNodeId, token],
  )

  const handleDropNode = useCallback(
    async (type: string, position: XYPosition) => {
      if (!env) return
      if (type === 'building') {
        await handleAddBuildingAtPosition(position)
      } else if (type === 'transformer') {
        const id = `transformer-custom-${Date.now()}`
        commitGridCanvasUpdate((prev) => ({
          ...prev,
          nodePositions: { ...prev.nodePositions, [id]: position },
        }))
        setSelectedNodeId(id)
      }
    },
    [commitGridCanvasUpdate, env, handleAddBuildingAtPosition, setSelectedNodeId],
  )

  /** Map coordinates are persisted on the building, independently of diagram positions. */
  const handleCreateBuildingOnMap = useCallback(
    async (location: { latitude: number; longitude: number }) => {
      if (!env || !token) throw new Error('The environment is not ready. Please try again.')
      const building = await createBuilding(token, env.id, {
        name: `Building ${buildings.length + 1}`,
        building_type: 'RESIDENTIAL',
        floor_area_m2: 100,
        ...location,
      })
      setBuildings((current) => [...current, building])
      setSelectedNodeId(`building-${building.id}`)
      void reverseGeocode(location.latitude, location.longitude)
        .then((address) => {
          if (address) return setBuildingParameters(token, building.id, { 'identity.address': address })
        })
        .catch(() => onError('Building created, but its street address could not be resolved.'))
    },
    [buildings.length, env, onError, setBuildings, setSelectedNodeId, token],
  )

  /** The map view's "place on the map": the building takes the point of the registered building the user picked. */
  const handlePlaceBuilding = useCallback(
    (buildingId: number, latitude: number, longitude: number) => {
      updateBuilding(token, buildingId, { latitude, longitude })
        .then((updated) => {
          setBuildings((prev) => prev.map((b) => (b.id === buildingId ? updated : b)))
          void reverseGeocode(latitude, longitude)
            .then((address) => {
              if (address) return setBuildingParameters(token, buildingId, { 'identity.address': address })
            })
            .catch(() => onError('Building location saved, but its street address could not be resolved.'))
        })
        .catch(() => onError('Could not save the building location.'))
    },
    [onError, setBuildings, token],
  )

  return {
    handleNodePositionChange,
    handleNodeSizeChange,
    handleCustomEdgeCreate,
    handleCustomEdgeDelete,
    handleNodesDelete,
    handleConnectNearby,
    handleConnectToNode,
    handleOrganizeGrid,
    handleApplyAutoLayout,
    handleArrangeNodes,
    handleAddBuildingAtPosition,
    handleDropNode,
    handleCreateBuildingOnMap,
    handlePlaceBuilding,
  }
}
