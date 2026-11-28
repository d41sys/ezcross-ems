'use client'

import { useCallback } from 'react'
import { useRouter } from 'next/navigation'
import {
  ApiError,
  createEnvironmentRun,
  startEnvironmentRun,
  updateEnvironment,
  type Environment,
  type EnvironmentRun,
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
import type { SimulationRow } from '@/components/dashboard/building-workspace'
import type { RunSimulationConfig } from '@/components/dashboard/dashboard-run-simulation-modal'

interface SimulationRunArgs {
  token: string
  env: Environment | null
  config: SystemConfig | null
  gridCanvasState: GridCanvasState | null
  buildingInfo: BuildingInfoState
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
  setEnv,
  setSimulationRows,
  setRunConfig,
  setEnvironmentRuns,
  startRunPolling,
}: SimulationRunArgs) {
  const router = useRouter()

  return useCallback(
    async (selectedIds: string[], rows: SimulationRow[], nextRunConfig: RunSimulationConfig) => {
      if (!token || !env || !config || !gridCanvasState) return

      const nextMetadata = {
        ...(env.metadata ?? {}),
        canvas_state: serializeCanvasState(config),
        grid_canvas_state: serializeGridCanvasState(gridCanvasState),
        simulation_rows: serializeSimulationRows(rows),
        building_info: buildingInfo,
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

        const run = await createEnvironmentRun(token, env.id, {
          algorithm: nextRunConfig.algorithm,
          selected_simulation_ids: selectedIds,
          input_metadata_snapshot: nextMetadata as Record<string, unknown>,
        })

        const startedRun = await startEnvironmentRun(token, env.id, run.id).catch(() => run)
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

        startRunPolling(startedRun.id)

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
    [token, env, config, gridCanvasState, buildingInfo, setEnv, setSimulationRows, setRunConfig, setEnvironmentRuns, startRunPolling, router],
  )
}
