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
  type EnvironmentMetadata,
  type GridCanvasState,
} from '@/lib/environment-metadata'
import { serializeCanvasState } from '@/lib/environment-editor-config'
import type { SystemConfig } from '@/components/energy-system/energy-system-flow'
import type { SimulationRow } from '@/components/dashboard/building-workspace'
import type { RunSimulationConfig } from '@/components/dashboard/dashboard-run-simulation-modal'

const AUTOSAVE_DEBOUNCE_MS = 450

/** A page that is closing may still finish a request up to this size (the browser allows 64 KiB). */
const KEEPALIVE_MAX_CHARS = 60_000
const SAVE_FAILED = 'Could not save your latest changes. The next change tries again.'

/** Everything a save writes, and where. */
interface Snapshot {
  token: string
  env: Environment
  config: SystemConfig
  gridCanvasState: GridCanvasState
  simulationRows: SimulationRow[]
  buildingInfo: BuildingInfoState
  runConfig: RunSimulationConfig
}

/** What is stored and what is on the screen, for one loaded environment. */
interface SaveState {
  saved: Snapshot | null
  latest: Snapshot | null
  /** Saves run one after the other, so an older one never lands last. */
  queue: Promise<void>
  /** The building settings were edited here and sent. */
  sentBuildingEdit: boolean
  /** A failure was reported and nothing has been saved since. */
  failed: boolean
}

const newSaveState = (): SaveState => ({
  saved: null,
  latest: null,
  queue: Promise.resolve(),
  sentBuildingEdit: false,
  failed: false,
})

// Only sizes `saved` already knows: a size that first appears later is a
// measurement by the canvas, not an edit. shortcut: a user resize of a bus with
// no stored size is also absorbed, but is saved with the next real edit.
function signatureOf(saved: Snapshot, of: Snapshot) {
  const nodeSizes = Object.fromEntries(
    Object.keys(saved.gridCanvasState.nodeSizes).map((id) => [id, of.gridCanvasState.nodeSizes[id]]),
  )
  return JSON.stringify([
    serializeCanvasState(of.config),
    { ...of.gridCanvasState, nodeSizes },
    serializeSimulationRows(of.simulationRows),
    of.buildingInfo,
    of.runConfig,
  ])
}

const isChanged = (saved: Snapshot, latest: Snapshot) => signatureOf(saved, saved) !== signatureOf(saved, latest)

function metadataOf(latest: Snapshot, editedBuilding: boolean): EnvironmentMetadata {
  const stored = latest.env.metadata as EnvironmentMetadata | null | undefined
  return {
    ...(stored ?? {}),
    canvas_state: serializeCanvasState(latest.config),
    grid_canvas_state: serializeGridCanvasState(latest.gridCanvasState),
    simulation_rows: serializeSimulationRows(latest.simulationRows),
    // A run stores the building and the experiments it ran with; those stay unless edited here. A save
    // that waited holds the environment from before an earlier one, so its stored copy is not used then.
    building_info: stored?.building_info && !editedBuilding ? stored.building_info : latest.buildingInfo,
    visualization_run: { ...stored?.visualization_run, ...latest.runConfig },
  }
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
  onError: (message: string) => void
}

/**
 * Debounced autosave of the canvas, the experiment rows, the building settings and the run settings.
 *
 * The first run after hydration is the baseline, so loading an environment does not trigger a write.
 * Bus sizes the canvas measures after first render are folded into the baseline instead of counting
 * as an edit. A failed save is reported once and tried again with the next change; leaving the page
 * sends what is still waiting.
 *
 * `saveNow` writes what is waiting right away. It throws when it cannot.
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
  onError,
}: AutosaveArgs): { saveNow: () => Promise<void> } {
  const stateRef = useRef<SaveState>(newSaveState())
  const callbacksRef = useRef({ onSaved, onUnauthorized, onError })
  useEffect(() => {
    callbacksRef.current = { onSaved, onUnauthorized, onError }
  })

  const write = useCallback((state: SaveState, leaving = false): Promise<void> => {
    const result = state.queue.then(async () => {
      const { saved, latest } = state
      if (!saved || !latest || !isChanged(saved, latest)) return
      const editedBuilding = state.sentBuildingEdit || latest.buildingInfo !== saved.buildingInfo
      const metadata = metadataOf(latest, editedBuilding)
      const keepalive = leaving && JSON.stringify(metadata).length < KEEPALIVE_MAX_CHARS
      const updated = await updateEnvironment(latest.token, latest.env.id, { metadata }, { keepalive })
      state.saved = latest
      state.sentBuildingEdit = editedBuilding
      state.failed = false
      if (stateRef.current === state) callbacksRef.current.onSaved(updated)
    })
    state.queue = result.catch(() => {})
    return result
  }, [])

  const autosave = useCallback(
    async (state: SaveState, leaving = false) => {
      try {
        await write(state, leaving)
      } catch (error) {
        if (error instanceof ApiError && error.status === 401) {
          callbacksRef.current.onUnauthorized()
          return
        }
        // Left because it was deleted: there is nothing to save to.
        if (leaving && error instanceof ApiError && error.status === 404) return
        if (!state.failed) callbacksRef.current.onError(SAVE_FAILED)
        state.failed = true
      }
    },
    [write],
  )

  // Each loaded environment has its own baseline. Leaving it, or the page, sends what is waiting.
  const envId = env?.id ?? null
  useEffect(() => {
    const state = newSaveState()
    stateRef.current = state
    const leave = () => void autosave(state, true)
    window.addEventListener('pagehide', leave)
    return () => {
      window.removeEventListener('pagehide', leave)
      leave()
    }
  }, [autosave, envId])

  useEffect(() => {
    if (!env || !config || !gridCanvasState || !token) return
    const state = stateRef.current
    const latest: Snapshot = { token, env, config, gridCanvasState, simulationRows, buildingInfo, runConfig }
    state.latest = latest

    const saved = state.saved
    if (!saved) {
      state.saved = latest
      return
    }
    if (!isChanged(saved, latest)) {
      state.saved = {
        ...saved,
        gridCanvasState: {
          ...saved.gridCanvasState,
          nodeSizes: { ...gridCanvasState.nodeSizes, ...saved.gridCanvasState.nodeSizes },
        },
      }
      return
    }

    const timeout = window.setTimeout(() => void autosave(state), AUTOSAVE_DEBOUNCE_MS)
    return () => window.clearTimeout(timeout)
  }, [autosave, buildingInfo, config, env, gridCanvasState, runConfig, simulationRows, token])

  const saveNow = useCallback(() => write(stateRef.current), [write])
  return { saveNow }
}
