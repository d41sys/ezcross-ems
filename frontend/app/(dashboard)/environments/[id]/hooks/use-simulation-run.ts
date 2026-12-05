'use client'

import { useCallback } from 'react'
import { useRouter } from 'next/navigation'
import {
  ApiError,
  createEnvironmentRun,
  updateEnvironment,
  type Environment,
  type EnvironmentRun,
  type LEC,
} from '@/lib/api'
import {
  extractStoredRunConfig,
  extractStoredSimulationRows,
  serializeGridCanvasState,
  serializeSimulationRows,
  type BuildingInfoState,
  type GridCanvasState,
} from '@/lib/environment-metadata'
import { serializeCanvasState } from '@/lib/environment-editor-config'
import type { SystemConfig } from '@/components/energy-system/energy-system-flow'
import type { SimulationRow, SimulationScope } from '@/components/dashboard/building-workspace'
import type { RunSimulationConfig } from '@/components/dashboard/dashboard-run-simulation-modal'

interface SimulationRunArgs {
  token: string
  env: Environment | null
  config: SystemConfig | null
  gridCanvasState: GridCanvasState | null
  buildingInfo: BuildingInfoState
  lecs: LEC[]
  setEnv: (env: Environment) => void
  setSimulationRows: (rows: SimulationRow[]) => void
  setRunConfig: (config: RunSimulationConfig) => void
  setEnvironmentRuns: React.Dispatch<React.SetStateAction<EnvironmentRun[]>>
  startRunPolling: (id: number) => void
}

/**
 * Orchestrates launching a simulation run: persists the current metadata snapshot,
 * creates and starts a backend run, records the run id, then navigates to the
 * visualization page while polling continues in the background.
 */
export function useSimulationRun({
  token,
  env,
  config,
  gridCanvasState,
  buildingInfo,
  lecs,
  setEnv,
  setSimulationRows,
  setRunConfig,
  setEnvironmentRuns,
  startRunPolling,
}: SimulationRunArgs) {
  const router = useRouter()

  return useCallback(
    async (selectedIds: string[], rows: SimulationRow[], nextRunConfig: RunSimulationConfig, scope: SimulationScope) => {
      if (!token || !env || !config || !gridCanvasState) return
      if (!scope || selectedIds.length === 0) throw new Error('Choose a building or community and at least one experiment.')
      const selectedRows = rows.filter((row) => selectedIds.includes(row.id))
      if (selectedRows.length !== selectedIds.length || selectedRows.some((row) => row.scopeKind !== scope.kind || row.scopeId !== scope.id)) {
        throw new Error('Selected experiments must belong to the same building or community.')
      }
      const community = scope.kind === 'community' ? lecs.find((lec) => lec.id === scope.id) : undefined
      if (scope.kind === 'community' && (!community || nextRunConfig.algorithm !== 'TROEF LEC Model')) {
        throw new Error('Choose a community and its LEC optimization model.')
      }
      if (scope.kind === 'building' && nextRunConfig.algorithm === 'TROEF LEC Model') {
        throw new Error('The LEC optimization model requires a community.')
      }

      const nextMetadata = {
        ...(env.metadata ?? {}),
        canvas_state: serializeCanvasState(config),
        grid_canvas_state: serializeGridCanvasState(gridCanvasState),
        simulation_rows: serializeSimulationRows(rows),
        scope,
        lec_id: community?.id ?? null,
        topologies: community?.topologies ?? {},
        building_info: {
          ...buildingInfo,
          name: scope.name,
          groupBuildingId: scope.kind === 'building' ? String(scope.id) : '',
        },
        visualization_run: {
          ...nextRunConfig,
          selectedIds,
        },
      }

      try {
        const updated = await updateEnvironment(token, env.id, { metadata: nextMetadata })
        setEnv(updated)
        setSimulationRows(extractStoredSimulationRows(updated))
        setRunConfig(extractStoredRunConfig(updated))

        // POST /environments/{id}/runs executes the simulation and returns the updated run directly.
        const startedRun = await createEnvironmentRun(token, env.id, {
          algorithm: nextRunConfig.algorithm,
          selected_simulation_ids: selectedIds,
          input_metadata_snapshot: nextMetadata as Record<string, unknown>,
        })
        setEnvironmentRuns((current) => [startedRun, ...current.filter((entry) => entry.id !== startedRun.id)])

        const metadataWithRunId = {
          ...(updated.metadata ?? {}),
          visualization_run: {
            ...nextRunConfig,
            selectedIds,
            runId: startedRun.id,
          },
        }
        const finalEnv = await updateEnvironment(token, env.id, { metadata: metadataWithRunId }).catch(() => updated)
        setEnv(finalEnv)

        if (startedRun.status === 'PENDING' || startedRun.status === 'QUEUED' || startedRun.status === 'RUNNING') {
          startRunPolling(startedRun.id)
        }

        const params = new URLSearchParams()
        if (selectedIds[0]) params.set('primary', selectedIds[0])
        if (selectedIds[1]) params.set('secondary', selectedIds[1])
        params.set('run_id', String(startedRun.id))

        router.push(`/environments/${env.id}/visualization?${params.toString()}`)
      } catch (error) {
        if (error instanceof ApiError && error.status === 401) {
          router.push('/auth/login')
          return
        }
        throw error
      }
    },
    [token, env, config, gridCanvasState, buildingInfo, lecs, setEnv, setSimulationRows, setRunConfig, setEnvironmentRuns, startRunPolling, router],
  )
}
