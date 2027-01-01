'use client'

import { useCallback, useEffect, useRef } from 'react'
import {
  ApiError,
  updateEnvironment,
  type Environment,
} from '@/lib/api'
import {
  serializeGridCanvasState,
  serializeSimulationRows,
  type BuildingInfoState,
  type GridCanvasState,
} from '@/lib/environment-metadata'
import { serializeCanvasState } from '@/lib/environment-editor-config'
import type { SystemConfig } from '@/components/energy-system/energy-system-flow'
import type { SimulationRow } from '@/components/dashboard/building-workspace'
import type { RunSimulationConfig } from '@/components/dashboard/dashboard-run-simulation-modal'

const AUTOSAVE_DEBOUNCE_MS = 450

interface Baseline {
  nodePositions: Record<string, unknown>
  gridCanvasState: GridCanvasState
  /** The rest of what a save writes. It does not start one: `saveNow` looks at it. */
  settings: Pick<AutosaveArgs, 'simulationRows' | 'buildingInfo' | 'runConfig'> & { config: SystemConfig }
}

function settingsSignature({ config, simulationRows, buildingInfo, runConfig }: Baseline['settings']) {
  return JSON.stringify([serializeCanvasState(config), serializeSimulationRows(simulationRows), buildingInfo, runConfig])
}

// Only sizes the baseline already knows: a size that first appears later is a
// measurement by the canvas, not an edit. shortcut: a user resize of a bus with
// no stored size is also absorbed, but is saved with the next real edit.
function signatureOf(known: Baseline, of: Baseline) {
  const nodeSizes = Object.fromEntries(
    Object.keys(known.gridCanvasState.nodeSizes).map((id) => [id, of.gridCanvasState.nodeSizes[id]]),
  )
  return JSON.stringify({
    nodePositions: of.nodePositions,
    gridCanvasState: { ...of.gridCanvasState, nodeSizes },
  })
}

interface AutosaveArgs {
  token: string
  env: Environment | null
  config: SystemConfig | null
  gridCanvasState: GridCanvasState | null
  simulationRows: SimulationRow[]
  buildingInfo: BuildingInfoState
  runConfig: RunSimulationConfig
  onSaved: (updated: Environment) => void
  onUnauthorized: () => void
}

/**
 * Debounced autosave of canvas/grid/simulation metadata.
 *
 * Only persists when the position-affecting signature changes, and skips the
 * first run after hydration so loading an environment does not trigger a write.
 * Bus sizes the canvas measures after first render are folded into the baseline
 * instead of counting as an edit.
 *
 * `saveNow` writes everything that differs from what was loaded or last saved, also what never
 * starts an autosave, such as an experiment row. It throws when it cannot.
 */
export function useEnvironmentAutosave({
  token,
  env,
  config,
  gridCanvasState,
  simulationRows,
  buildingInfo,
  runConfig,
  onSaved,
  onUnauthorized,
}: AutosaveArgs): { saveNow: () => Promise<void> } {
  const baselineRef = useRef<Baseline | null>(null)
  const saveNowRef = useRef<(() => Promise<void>) | null>(null)

  // Reset the baseline whenever a different environment loads.
  const envId = env?.id ?? null
  useEffect(() => {
    baselineRef.current = null
    saveNowRef.current = null
  }, [envId])

  useEffect(() => {
    if (!env || !config || !gridCanvasState || !token) return

    const nodePositions = config.nodePositions ?? {}
    const current: Baseline = {
      nodePositions,
      gridCanvasState,
      settings: { config, simulationRows, buildingInfo, runConfig },
    }

    async function save() {
      if (!env || !config || !gridCanvasState) return
      const nextMetadata = {
        ...(env.metadata ?? {}),
        canvas_state: serializeCanvasState(config),
        grid_canvas_state: serializeGridCanvasState(gridCanvasState),
        simulation_rows: serializeSimulationRows(simulationRows),
        building_info: buildingInfo,
        visualization_run: runConfig,
      }
      const updated = await updateEnvironment(token, env.id, { metadata: nextMetadata })
      onSaved(updated)
      baselineRef.current = current
    }

    saveNowRef.current = async () => {
      const known = baselineRef.current
      if (!known) return
      const same =
        signatureOf(known, known) === signatureOf(known, current) &&
        settingsSignature(known.settings) === settingsSignature(current.settings)
      if (!same) await save()
    }

    const baseline = baselineRef.current
    if (!baseline) {
      baselineRef.current = current
      return
    }

    if (signatureOf(baseline, baseline) === signatureOf(baseline, current)) {
      baselineRef.current = {
        ...baseline,
        gridCanvasState: {
          ...baseline.gridCanvasState,
          nodeSizes: { ...gridCanvasState.nodeSizes, ...baseline.gridCanvasState.nodeSizes },
        },
      }
      return
    }

    const timeout = window.setTimeout(async () => {
      try {
        await save()
      } catch (error) {
        if (error instanceof ApiError && error.status === 401) {
          onUnauthorized()
        }
      }
    }, AUTOSAVE_DEBOUNCE_MS)

    return () => window.clearTimeout(timeout)
  }, [buildingInfo, config, env, gridCanvasState, onSaved, onUnauthorized, runConfig, simulationRows, token])

  const saveNow = useCallback(async () => {
    await saveNowRef.current?.()
  }, [])
  return { saveNow }
}
