'use client'

import { useEffect, useState } from 'react'
import {
  getAssets,
  getBuildings,
  getEnvironment,
  getLecs,
  listEnvironmentRuns,
  type Asset,
  type Building,
  type Environment,
  type EnvironmentRun,
  type LEC,
} from '@/lib/api'
import {
  extractGridCanvasState,
  extractStoredBuildingInfo,
  extractStoredRunConfig,
  extractStoredSimulationRows,
  type BuildingInfoState,
  type GridCanvasState,
} from '@/lib/environment-metadata'
import { buildSystemConfig } from '@/lib/environment-editor-config'
import type { SystemConfig } from '@/components/energy-system/energy-system-flow'
import type { SimulationRow } from '@/components/dashboard/building-workspace'
import type { RunSimulationConfig } from '@/components/dashboard/dashboard-run-simulation-modal'

const DEFAULT_BUILDING_INFO: BuildingInfoState = {
  name: '',
  groupBuildingId: '',
  address: '',
  useThermalDemand: true,
  parameterFileName: '',
  weatherAddress: '',
  retrofitPackage: 'Basecase',
  retrofitParameters: '5.25,3.5,1.43,0.5',
}

const MIN_LOADING_MS = 600

export interface EnvironmentData {
  env: Environment | null
  setEnv: React.Dispatch<React.SetStateAction<Environment | null>>
  buildings: Building[]
  setBuildings: React.Dispatch<React.SetStateAction<Building[]>>
  assets: Asset[]
  setAssets: React.Dispatch<React.SetStateAction<Asset[]>>
  lecs: LEC[]
  setLecs: React.Dispatch<React.SetStateAction<LEC[]>>
  environmentRuns: EnvironmentRun[]
  setEnvironmentRuns: React.Dispatch<React.SetStateAction<EnvironmentRun[]>>
  gridCanvasState: GridCanvasState | null
  setGridCanvasState: React.Dispatch<React.SetStateAction<GridCanvasState | null>>
  simulationRows: SimulationRow[]
  setSimulationRows: React.Dispatch<React.SetStateAction<SimulationRow[]>>
  buildingInfo: BuildingInfoState
  setBuildingInfo: React.Dispatch<React.SetStateAction<BuildingInfoState>>
  runConfig: RunSimulationConfig
  setRunConfig: React.Dispatch<React.SetStateAction<RunSimulationConfig>>
  loading: boolean
  minDone: boolean
}

interface EnvironmentDataArgs {
  token: string
  envId: number
  status: string
  onLoaded: (config: SystemConfig, gridCanvasState: GridCanvasState) => void
  onLoadError: () => void
  onUnauthenticated: () => void
}

/**
 * Loads all environment entities on mount and owns their state. Derived canvas
 * config + grid state are handed to `onLoaded` so history/autosave can hydrate.
 */
export function useEnvironmentData({
  token,
  envId,
  status,
  onLoaded,
  onLoadError,
  onUnauthenticated,
}: EnvironmentDataArgs): EnvironmentData {
  const [env, setEnv] = useState<Environment | null>(null)
  const [buildings, setBuildings] = useState<Building[]>([])
  const [assets, setAssets] = useState<Asset[]>([])
  const [lecs, setLecs] = useState<LEC[]>([])
  const [environmentRuns, setEnvironmentRuns] = useState<EnvironmentRun[]>([])
  const [gridCanvasState, setGridCanvasState] = useState<GridCanvasState | null>(null)
  const [simulationRows, setSimulationRows] = useState<SimulationRow[]>([])
  const [runConfig, setRunConfig] = useState<RunSimulationConfig>({
    algorithm: 'TROEF Building Model',
    selectedKpis: ['SC', 'SS', 'BESS', 'FP', 'Cap', 'Cost'],
  })
  const [buildingInfo, setBuildingInfo] = useState<BuildingInfoState>(DEFAULT_BUILDING_INFO)
  const [loading, setLoading] = useState(true)
  const [minDone, setMinDone] = useState(false)

  useEffect(() => {
    if (status === 'unauthenticated') {
      onUnauthenticated()
      return
    }
    if (status !== 'authenticated' || !token) return

    // A load that was replaced (dev double mount, new token) must not land: it would reset the
    // selection and the undo history after the user has already started working.
    let stale = false
    Promise.all([
      getEnvironment(token, envId),
      getBuildings(token, envId),
      getAssets(token, envId),
      getLecs(token, envId),
      listEnvironmentRuns(token, envId),
    ])
      .then(([nextEnv, nextBuildings, nextAssets, nextLecs, nextRuns]) => {
        if (stale) return
        const nextConfig = buildSystemConfig(nextBuildings, nextAssets, nextEnv)
        const nextGridCanvasState = extractGridCanvasState(nextEnv)
        setEnv(nextEnv)
        setBuildings(nextBuildings)
        setAssets(nextAssets)
        setLecs(nextLecs)
        setEnvironmentRuns(nextRuns)
        setGridCanvasState(nextGridCanvasState)
        setBuildingInfo(
          extractStoredBuildingInfo(nextEnv, String(nextBuildings[0]?.id ?? ''), nextBuildings[0]?.name),
        )
        const nextSimulationRows = extractStoredSimulationRows(nextEnv)
        setSimulationRows(nextSimulationRows)
        setRunConfig(extractStoredRunConfig(nextEnv))
        onLoaded(nextConfig, nextGridCanvasState)
      })
      .catch(() => { if (!stale) onLoadError() })
      .finally(() => { if (!stale) setLoading(false) })

    const minTimer = setTimeout(() => setMinDone(true), MIN_LOADING_MS)
    return () => {
      stale = true
      clearTimeout(minTimer)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [status, token, envId])

  return {
    env,
    setEnv,
    buildings,
    setBuildings,
    assets,
    setAssets,
    lecs,
    setLecs,
    environmentRuns,
    setEnvironmentRuns,
    gridCanvasState,
    setGridCanvasState,
    simulationRows,
    setSimulationRows,
    buildingInfo,
    setBuildingInfo,
    runConfig,
    setRunConfig,
    loading,
    minDone,
  }
}
