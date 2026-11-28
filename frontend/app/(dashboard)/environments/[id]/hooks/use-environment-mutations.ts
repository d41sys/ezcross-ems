'use client'

import { useCallback, useState } from 'react'
import {
  ApiError,
  deleteBuilding,
  deleteEnvironment,
  deleteLec,
  updateEnvironment,
  uploadEnvironmentFile,
  type Building,
  type Environment,
  type LEC,
} from '@/lib/api'
import {
  serializeGridCanvasState,
  serializeSimulationRows,
  type BuildingInfoState,
  type EnvironmentMetadata,
  type GridCanvasState,
} from '@/lib/environment-metadata'
import { serializeCanvasState } from '@/lib/environment-editor-config'
import type { SystemConfig } from '@/components/energy-system/energy-system-flow'
import type { NodeState } from '@/components/energy-system/types'
import type { SimulationRow } from '@/components/dashboard/building-workspace'
import type { RunSimulationConfig } from '@/components/dashboard/dashboard-run-simulation-modal'

interface EnvironmentMutationsArgs {
  token: string
  env: Environment | null
  config: SystemConfig | null
  gridCanvasState: GridCanvasState | null
  buildingInfo: BuildingInfoState
  runConfig: RunSimulationConfig
  simulationRows: SimulationRow[]
  selectedLecId: number | null
  setEnv: React.Dispatch<React.SetStateAction<Environment | null>>
  setConfig: React.Dispatch<React.SetStateAction<SystemConfig | null>>
  setBuildings: React.Dispatch<React.SetStateAction<Building[]>>
  setLecs: React.Dispatch<React.SetStateAction<LEC[]>>
  setBuildingInfo: React.Dispatch<React.SetStateAction<BuildingInfoState>>
  setSelectedLecId: (id: number | null) => void
  commitConfigUpdate: (updater: (prev: SystemConfig) => SystemConfig) => void
  commitGridCanvasUpdate: (updater: (prev: GridCanvasState) => GridCanvasState) => void
  onError: (message: string) => void
  onUnauthorized: () => void
  onDeleted: () => void
}

/**
 * Environment-level and node-level mutations that write to the backend:
 * deletion (node/building/LEC/environment), file uploads, status toggle, rename,
 * and metadata import/export. Errors surface through `onError` (a toast), never
 * `window.alert`; rename is dialog-driven, never `window.prompt`.
 */
export function useEnvironmentMutations(args: EnvironmentMutationsArgs) {
  const {
    token,
    env,
    config,
    gridCanvasState,
    buildingInfo,
    runConfig,
    simulationRows,
    selectedLecId,
    setEnv,
    setConfig,
    setBuildings,
    setLecs,
    setBuildingInfo,
    setSelectedLecId,
    commitConfigUpdate,
    commitGridCanvasUpdate,
    onError,
    onUnauthorized,
    onDeleted,
  } = args

  const [isUpdatingStatus, setIsUpdatingStatus] = useState(false)
  const [renameOpen, setRenameOpen] = useState(false)

  function buildMetadata(
    overrides: Partial<EnvironmentMetadata> = {},
    nextConfig: SystemConfig | null = config,
    nextBuildingInfo: BuildingInfoState = buildingInfo,
  ): EnvironmentMetadata {
    return {
      ...(env?.metadata ?? {}),
      canvas_state: nextConfig ? serializeCanvasState(nextConfig) : env?.metadata?.canvas_state,
      grid_canvas_state: gridCanvasState ? serializeGridCanvasState(gridCanvasState) : env?.metadata?.grid_canvas_state,
      simulation_rows: serializeSimulationRows(simulationRows),
      building_info: nextBuildingInfo,
      visualization_run: runConfig,
      ...overrides,
    }
  }

  const handleNodeFileUpload = useCallback(
    async (nodeId: string, category: 'demand' | 'pv', file: File) => {
      if (!token || !env || !config || !gridCanvasState) return
      try {
        const stored = await uploadEnvironmentFile(token, env.id, category === 'pv' ? 'pv' : 'demand', file)
        const nextNodePatch: Partial<NodeState> =
          category === 'pv'
            ? { pv_file_name: stored.fileName, pv_file_path: stored.filePath }
            : { demand_profile_file_name: stored.fileName, demand_profile_file_path: stored.filePath }

        const nextConfig: SystemConfig = {
          ...config,
          nodeStates: {
            ...config.nodeStates,
            [nodeId]: { ...(config.nodeStates[nodeId] ?? {}), ...nextNodePatch } as NodeState,
          },
        }
        const nextMetadata = buildMetadata(
          {
            asset_files: {
              ...(env.metadata?.asset_files ?? {}),
              ...(category === 'pv'
                ? { pv_generation_csv: { fileName: stored.fileName, filePath: stored.filePath, uploadedAt: stored.uploadedAt } }
                : { electricity_demand_csv: { fileName: stored.fileName, filePath: stored.filePath, uploadedAt: stored.uploadedAt } }),
            },
          },
          nextConfig,
        )
        const updated = await updateEnvironment(token, env.id, { metadata: nextMetadata })
        setEnv(updated)
        setConfig(nextConfig)
      } catch {
        onError('File upload failed. Please try again.')
      }
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [token, env, config, gridCanvasState, buildingInfo, runConfig, simulationRows, onError],
  )

  const handleStatusToggle = useCallback(async () => {
    if (!token || !env || isUpdatingStatus) return
    const nextStatus = env.status === 'PUBLISHED' ? 'DRAFT' : 'PUBLISHED'
    setIsUpdatingStatus(true)
    try {
      const updated = await updateEnvironment(token, env.id, { status: nextStatus })
      setEnv(updated)
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) {
        onUnauthorized()
        return
      }
      onError('Could not update status. Please try again.')
    } finally {
      setIsUpdatingStatus(false)
    }
  }, [env, isUpdatingStatus, onError, onUnauthorized, setEnv, token])

  const [isRenaming, setIsRenaming] = useState(false)

  const submitRename = useCallback(
    async (rawName: string) => {
      const nextName = rawName.trim()
      if (!token || !env || !nextName || nextName === env.name) {
        setRenameOpen(false)
        return
      }
      setIsRenaming(true)
      try {
        const updated = await updateEnvironment(token, env.id, { name: nextName })
        setEnv(updated)
        setRenameOpen(false)
      } catch (error) {
        if (error instanceof ApiError && error.status === 401) {
          onUnauthorized()
          return
        }
        onError('Could not rename environment. Please try again.')
      } finally {
        setIsRenaming(false)
      }
    },
    [env, onError, onUnauthorized, setEnv, token],
  )

  const handleDeleteEnvironment = useCallback(async () => {
    if (!token || !env) return
    try {
      await deleteEnvironment(token, env.id)
      onDeleted()
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) {
        onUnauthorized()
        return
      }
      onError('Could not delete environment. Please try again.')
    }
  }, [env, onDeleted, onError, onUnauthorized, token])

  const handleExportMetadata = useCallback(() => {
    if (!env) return
    const blob = new Blob([JSON.stringify(env.metadata ?? {}, null, 2)], { type: 'application/json' })
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    link.download = `${env.name || 'environment'}-metadata.json`
    link.click()
    URL.revokeObjectURL(url)
  }, [env])

  const handleImportMetadata = useCallback(
    async (file: File, rebuild: (updated: Environment) => void) => {
      if (!token || !env) return
      try {
        const text = await file.text()
        const metadata = JSON.parse(text) as EnvironmentMetadata
        const updated = await updateEnvironment(token, env.id, { metadata })
        rebuild(updated)
      } catch (error) {
        if (error instanceof ApiError && error.status === 401) {
          onUnauthorized()
          return
        }
        onError('Could not import metadata. Check the file and try again.')
      }
    },
    [env, onError, onUnauthorized, token],
  )

  const handleDeleteNode = useCallback(
    async (nodeId: string) => {
      const lecId = nodeId.startsWith('lec-') ? Number(nodeId.slice(4)) : null
      if (lecId != null && Number.isFinite(lecId)) {
        try {
          await deleteLec(token, lecId)
          setLecs((prev) => prev.filter((lec) => lec.id !== lecId))
          if (selectedLecId === lecId) setSelectedLecId(null)
        } catch {
          onError('Could not delete energy community. Please try again.')
          return
        }
      }

      if (nodeId.startsWith('building-')) {
        const buildingId = Number(nodeId.slice('building-'.length))
        if (Number.isFinite(buildingId)) {
          try {
            await deleteBuilding(token, buildingId)
            setBuildings((prev) => prev.filter((b) => b.id !== buildingId))
            commitGridCanvasUpdate((prev) => {
              const nextBuildingPositions = { ...prev.buildingNodePositions }
              delete nextBuildingPositions[nodeId]
              delete nextBuildingPositions[String(buildingId)]
              return {
                ...prev,
                buildingNodePositions: nextBuildingPositions,
                customEdges: prev.customEdges.filter((e) => e.source !== nodeId && e.target !== nodeId),
              }
            })
          } catch {
            onError('Could not delete building. Please try again.')
          }
        }
        return
      }

      if (nodeId.startsWith('transformer-custom-')) {
        commitGridCanvasUpdate((prev) => {
          const nextNodePositions = { ...prev.nodePositions }
          delete nextNodePositions[nodeId]
          return {
            ...prev,
            nodePositions: nextNodePositions,
            customEdges: prev.customEdges.filter((e) => e.source !== nodeId && e.target !== nodeId),
          }
        })
        return
      }

      commitConfigUpdate((prev) => {
        const nextPositions = { ...(prev.nodePositions ?? {}) }
        delete nextPositions[nodeId]
        const nextNodeStates = { ...prev.nodeStates }
        delete nextNodeStates[nodeId]
        return {
          ...prev,
          hasPv: nodeId === 'pv' ? false : prev.hasPv,
          hasBess: nodeId === 'bess' ? false : prev.hasBess,
          hasHeatPump: nodeId === 'heatPump' ? false : prev.hasHeatPump,
          hasBoiler: nodeId === 'boiler' ? false : prev.hasBoiler,
          nodePositions: nextPositions,
          nodeStates: nextNodeStates,
        }
      })
    },
    [commitConfigUpdate, commitGridCanvasUpdate, onError, selectedLecId, setBuildings, setLecs, setSelectedLecId, token],
  )

  return {
    isUpdatingStatus,
    isRenaming,
    setRenaming: setIsRenaming,
    renameOpen,
    setRenameOpen,
    submitRename,
    handleNodeFileUpload,
    handleStatusToggle,
    handleDeleteEnvironment,
    handleExportMetadata,
    handleImportMetadata,
    handleDeleteNode,
  }
}
