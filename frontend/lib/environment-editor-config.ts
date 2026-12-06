import type { Asset, Building, Environment } from '@/lib/api'
import { extractStoredCanvasState, type BuildingInfoState, type StoredCanvasState } from '@/lib/environment-metadata'
import type { SystemConfig } from '@/components/energy-system/energy-system-flow'
import type { NodeState } from '@/components/energy-system/types'
import type { SimulationDraft } from '@/components/dashboard/dashboard-create-scenario-modal'

const SECONDS_PER_YEAR_HOURS = 8760

export function createDefaultNodeState(overrides?: Partial<NodeState>): NodeState {
  return {
    enabled: true,
    capacity_kw: 0,
    efficiency: 1,
    storage_kwh: 0,
    description: '',
    label: '',
    pv_factor: 1,
    battery_scale: 1,
    battery_rate: 0,
    battery_use: 100,
    soc_min: 20,
    soc_max: 90,
    initial_soc: 50,
    end_soc: 50,
    ramp_rate_kw: 0,
    cycle_limit_per_day: 1,
    charge_efficiency: 95,
    discharge_efficiency: 95,
    power_contract_kw: 0,
    ...overrides,
  }
}

export function serializeCanvasState(config: SystemConfig): StoredCanvasState {
  return {
    hasPv: config.hasPv,
    hasBess: config.hasBess,
    hasHeatPump: config.hasHeatPump,
    hasBoiler: config.hasBoiler,
    nodeStates: config.nodeStates,
    nodePositions: config.nodePositions ?? {},
  }
}

function formatSimulationNumber(value: number | undefined, digits = 2): string {
  const numeric = Number(value ?? 0)
  return (Number.isFinite(numeric) ? numeric : 0).toFixed(digits)
}

function assetTypeToNodeId(assetType: string): string | null {
  const map: Record<string, string> = {
    SOLAR_PV: 'pv',
    BATTERY: 'bess',
    HEAT_PUMP: 'heatPump',
    BOILER: 'boiler',
  }
  return map[assetType] ?? null
}

export function buildSimulationDraftDefaults(
  environment: Environment,
  config: SystemConfig,
  buildingInfo: BuildingInfoState,
): SimulationDraft {
  const pvState = config.nodeStates.pv ?? createDefaultNodeState()
  const bessState = config.nodeStates.bess ?? createDefaultNodeState()
  const electricityDemandState = config.nodeStates.elecDemand ?? createDefaultNodeState()

  return {
    description: environment.name ? `${environment.name} simulation` : '',
    year: '2021',
    isThermal: buildingInfo.useThermalDemand ? 'Yes' : 'No',
    retrofitPackage: buildingInfo.retrofitPackage || 'Basecase',
    retrofitParameters: buildingInfo.retrofitParameters || '0.0,0.0,0.0,0.0',
    pvFactor: formatSimulationNumber(pvState.pv_factor, 2),
    batteryCapacity: formatSimulationNumber(bessState.storage_kwh, 2),
    batteryScale: formatSimulationNumber(bessState.battery_scale, 2),
    batteryCycle: Number.isFinite(bessState.cycle_limit_per_day) ? String(bessState.cycle_limit_per_day) : '1',
    batteryUse: formatSimulationNumber(bessState.battery_use, 2),
    batteryRate: formatSimulationNumber(bessState.battery_rate, 2),
    socMin: formatSimulationNumber(bessState.soc_min, 2),
    socMax: formatSimulationNumber(bessState.soc_max, 2),
    socLast: formatSimulationNumber(bessState.end_soc, 2),
    powerContract: formatSimulationNumber(electricityDemandState.power_contract_kw, 2),
    chargeEff: formatSimulationNumber(bessState.charge_efficiency, 2),
    dischargeEff: formatSimulationNumber(bessState.discharge_efficiency, 2),
    status: 'pending',
  }
}

export function buildSystemConfig(buildings: Building[], assets: Asset[], environment: Environment): SystemConfig {
  const hasPv = assets.some((a) => a.asset_type === 'SOLAR_PV')
  const hasBess = assets.some((a) => a.asset_type === 'BATTERY')
  const hasHeatPump = assets.some((a) => a.asset_type === 'HEAT_PUMP')
  const hasBoiler = assets.some((a) => a.asset_type === 'BOILER')

  const totalElec = buildings.reduce((sum, building) => {
    const demand = building.electricity_demand_kwh_m2_yr ?? 0
    const area = building.floor_area_m2
    return sum + (Number.isFinite(demand) && Number.isFinite(area) ? demand * area : 0)
  }, 0)
  const totalHeat = buildings.reduce((sum, building) => {
    const demand = building.heating_demand_kwh_m2_yr ?? 0
    const area = building.floor_area_m2
    return sum + (Number.isFinite(demand) && Number.isFinite(area) ? demand * area : 0)
  }, 0)

  const nodeStates: SystemConfig['nodeStates'] = {}
  for (const asset of assets) {
    const kind = assetTypeToNodeId(asset.asset_type)
    if (!kind) continue
    nodeStates[kind] = {
      ...createDefaultNodeState(),
      capacity_kw: asset.capacity_kw,
      efficiency: asset.efficiency ?? 1,
      storage_kwh: asset.storage_kwh ?? 0,
    }
  }

  const baseConfig: SystemConfig = {
    hasPv,
    hasBess,
    hasHeatPump,
    hasBoiler,
    heat_demand_kw: Math.round(totalHeat / SECONDS_PER_YEAR_HOURS),
    elec_demand_kw: Math.round(totalElec / SECONDS_PER_YEAR_HOURS),
    nodeStates,
    nodePositions: {},
  }

  const savedCanvasState = extractStoredCanvasState(environment)
  if (!savedCanvasState) {
    return baseConfig
  }

  return {
    ...baseConfig,
    hasPv: savedCanvasState.hasPv,
    hasBess: savedCanvasState.hasBess,
    hasHeatPump: savedCanvasState.hasHeatPump,
    hasBoiler: savedCanvasState.hasBoiler,
    nodeStates: {
      ...baseConfig.nodeStates,
      ...savedCanvasState.nodeStates,
    },
    nodePositions: savedCanvasState.nodePositions ?? {},
  }
}
