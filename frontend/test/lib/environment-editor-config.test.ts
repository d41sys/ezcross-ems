import { describe, it, expect } from 'vitest'
import {
  buildSimulationDraftDefaults,
  buildSystemConfig,
  createDefaultNodeState,
  serializeCanvasState,
} from '@/lib/environment-editor-config'
import type { Asset, Building, Environment } from '@/lib/api'
import type { BuildingInfoState } from '@/lib/environment-metadata'
import type { SystemConfig } from '@/components/energy-system/energy-system-flow'

function makeEnvironment(overrides: Partial<Environment> = {}): Environment {
  return {
    id: 1,
    name: 'Eindhoven Campus',
    description: null,
    environment_type: 'BUILDING',
    status: 'DRAFT',
    country: 'NL',
    latitude: 51.44,
    longitude: 5.47,
    metadata: null,
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    ...overrides,
  }
}

function makeBuilding(overrides: Partial<Building> = {}): Building {
  return {
    id: 10,
    name: 'Lab Building',
    building_type: 'OFFICE',
    floor_area_m2: 1000,
    num_floors: 3,
    construction_year: 2015,
    height_m: 12,
    latitude: null,
    longitude: null,
    is_energy_hub: false,
    connected_to_network: true,
    heating_demand_kwh_m2_yr: 87.6,
    cooling_demand_kwh_m2_yr: 20,
    electricity_demand_kwh_m2_yr: 175.2,
    environment_id: 1,
    ...overrides,
  }
}

function makeAsset(overrides: Partial<Asset> = {}): Asset {
  return {
    id: 100,
    name: 'Rooftop PV',
    asset_type: 'SOLAR_PV',
    capacity_kw: 50,
    storage_kwh: null,
    efficiency: 0.92,
    environment_id: 1,
    building_id: 10,
    ...overrides,
  }
}

function makeBuildingInfo(overrides: Partial<BuildingInfoState> = {}): BuildingInfoState {
  return {
    name: 'Lab Building',
    groupBuildingId: 'G-1',
    address: 'Groene Loper 1',
    useThermalDemand: true,
    parameterFileName: '',
    weatherAddress: 'Eindhoven',
    retrofitPackage: 'DeepRetrofit',
    retrofitParameters: '1.0,2.0,3.0,4.0',
    ...overrides,
  }
}

describe('createDefaultNodeState', () => {
  it('returns the canonical default node state values', () => {
    expect(createDefaultNodeState()).toEqual({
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
    })
  })

  it('applies partial overrides without mutating defaults on subsequent calls', () => {
    const custom = createDefaultNodeState({
      enabled: false,
      capacity_kw: 120,
      soc_min: 10,
      soc_max: 95,
      label: 'Main BESS',
    })

    expect(custom.enabled).toBe(false)
    expect(custom.capacity_kw).toBe(120)
    expect(custom.soc_min).toBe(10)
    expect(custom.soc_max).toBe(95)
    expect(custom.label).toBe('Main BESS')
    expect(custom.charge_efficiency).toBe(95)

    // Defaults remain untouched
    expect(createDefaultNodeState().capacity_kw).toBe(0)
  })
})

describe('serializeCanvasState', () => {
  it('extracts stored canvas flags, nodeStates, and defaults missing nodePositions to {}', () => {
    const pv = createDefaultNodeState({ capacity_kw: 40 })
    const config: SystemConfig = {
      hasPv: true,
      hasBess: false,
      hasHeatPump: true,
      hasBoiler: false,
      heat_demand_kw: 12,
      elec_demand_kw: 25,
      nodeStates: { pv },
    }

    expect(serializeCanvasState(config)).toEqual({
      hasPv: true,
      hasBess: false,
      hasHeatPump: true,
      hasBoiler: false,
      nodeStates: { pv },
      nodePositions: {},
    })
  })

  it('preserves explicit nodePositions when present', () => {
    const config: SystemConfig = {
      hasPv: false,
      hasBess: true,
      hasHeatPump: false,
      hasBoiler: true,
      heat_demand_kw: 0,
      elec_demand_kw: 0,
      nodeStates: {},
      nodePositions: { bess: { x: 100, y: 240 } },
    }

    expect(serializeCanvasState(config).nodePositions).toEqual({
      bess: { x: 100, y: 240 },
    })
  })
})

describe('buildSimulationDraftDefaults', () => {
  it('formats configured PV, BESS, electricity demand, and building info into a SimulationDraft', () => {
    const config: SystemConfig = {
      hasPv: true,
      hasBess: true,
      hasHeatPump: false,
      hasBoiler: false,
      heat_demand_kw: 10,
      elec_demand_kw: 20,
      nodeStates: {
        pv: createDefaultNodeState({ pv_factor: 1.25 }),
        bess: createDefaultNodeState({
          storage_kwh: 250.5,
          battery_scale: 1.5,
          cycle_limit_per_day: 2,
          battery_use: 85,
          battery_rate: 0.5,
          soc_min: 15,
          soc_max: 95,
          end_soc: 60,
          charge_efficiency: 92.5,
          discharge_efficiency: 91.25,
        }),
        elecDemand: createDefaultNodeState({ power_contract_kw: 180 }),
      },
    }

    const draft = buildSimulationDraftDefaults(makeEnvironment(), config, makeBuildingInfo())

    expect(draft).toEqual({
      description: 'Eindhoven Campus simulation',
      year: '2021',
      isThermal: 'Yes',
      retrofitPackage: 'DeepRetrofit',
      retrofitParameters: '1.0,2.0,3.0,4.0',
      pvFactor: '1.25',
      batteryCapacity: '250.50',
      batteryScale: '1.50',
      batteryCycle: '2',
      batteryUse: '85.00',
      batteryRate: '0.50',
      socMin: '15.00',
      socMax: '95.00',
      socLast: '60.00',
      powerContract: '180.00',
      chargeEff: '92.50',
      dischargeEff: '91.25',
      status: 'pending',
    })
  })

  it('applies fallback defaults when nodeStates are absent, environment name is empty, or numbers are non-finite', () => {
    const config: SystemConfig = {
      hasPv: false,
      hasBess: false,
      hasHeatPump: false,
      hasBoiler: false,
      heat_demand_kw: 0,
      elec_demand_kw: 0,
      nodeStates: {
        bess: createDefaultNodeState({
          storage_kwh: Number.NaN,
          cycle_limit_per_day: Number.NaN,
          charge_efficiency: Number.POSITIVE_INFINITY,
        }),
      },
    }

    const draft = buildSimulationDraftDefaults(
      makeEnvironment({ name: '' }),
      config,
      makeBuildingInfo({
        useThermalDemand: false,
        retrofitPackage: '',
        retrofitParameters: '',
      }),
    )

    expect(draft.description).toBe('')
    expect(draft.isThermal).toBe('No')
    expect(draft.retrofitPackage).toBe('Basecase')
    expect(draft.retrofitParameters).toBe('0.0,0.0,0.0,0.0')
    expect(draft.pvFactor).toBe('1.00')
    expect(draft.batteryCapacity).toBe('0.00')
    expect(draft.batteryCycle).toBe('1')
    expect(draft.chargeEff).toBe('0.00')
    expect(draft.powerContract).toBe('0.00')
    expect(draft.status).toBe('pending')
  })
})

describe('buildSystemConfig', () => {
  it('computes annual average demand kW and maps known asset types while ignoring unknown ones', () => {
    const buildings: Building[] = [
      makeBuilding({
        floor_area_m2: 1000,
        electricity_demand_kwh_m2_yr: 175.2, // 175,200 kWh/yr / 8760 = 20 kW
        heating_demand_kwh_m2_yr: 87.6, // 87,600 kWh/yr / 8760 = 10 kW
      }),
      makeBuilding({
        id: 11,
        floor_area_m2: 500,
        electricity_demand_kwh_m2_yr: null,
        heating_demand_kwh_m2_yr: 175.2, // 87,600 kWh/yr / 8760 = 10 kW
      }),
    ]
    const assets: Asset[] = [
      makeAsset({ asset_type: 'SOLAR_PV', capacity_kw: 75, efficiency: 0.9, storage_kwh: null }),
      makeAsset({ id: 101, asset_type: 'BATTERY', capacity_kw: 40, storage_kwh: 120, efficiency: null }),
      makeAsset({ id: 102, asset_type: 'HEAT_PUMP', capacity_kw: 30, efficiency: 3.5 }),
      makeAsset({ id: 103, asset_type: 'BOILER', capacity_kw: 60, efficiency: 0.95 }),
      makeAsset({ id: 104, asset_type: 'EV_CHARGER', capacity_kw: 22 }), // unmapped -> ignored
    ]

    const config = buildSystemConfig(buildings, assets, makeEnvironment())

    expect(config.hasPv).toBe(true)
    expect(config.hasBess).toBe(true)
    expect(config.hasHeatPump).toBe(true)
    expect(config.hasBoiler).toBe(true)
    expect(config.elec_demand_kw).toBe(20)
    expect(config.heat_demand_kw).toBe(20)
    expect(Object.keys(config.nodeStates).sort()).toEqual(['bess', 'boiler', 'heatPump', 'pv'])
    expect(config.nodeStates.pv).toMatchObject({ capacity_kw: 75, efficiency: 0.9, storage_kwh: 0 })
    expect(config.nodeStates.bess).toMatchObject({ capacity_kw: 40, efficiency: 1, storage_kwh: 120 })
    expect(config.nodeStates.heatPump).toMatchObject({ capacity_kw: 30, efficiency: 3.5 })
    expect(config.nodeStates.boiler).toMatchObject({ capacity_kw: 60, efficiency: 0.95 })
    expect(config.nodePositions).toEqual({})
  })

  it('handles empty buildings/assets and guards non-finite building demand inputs', () => {
    const emptyConfig = buildSystemConfig([], [], makeEnvironment())
    expect(emptyConfig).toEqual({
      hasPv: false,
      hasBess: false,
      hasHeatPump: false,
      hasBoiler: false,
      heat_demand_kw: 0,
      elec_demand_kw: 0,
      nodeStates: {},
      nodePositions: {},
    })

    const badBuildings = [
      makeBuilding({
        floor_area_m2: Number.NaN,
        electricity_demand_kwh_m2_yr: 100,
        heating_demand_kwh_m2_yr: Number.POSITIVE_INFINITY,
      }),
    ]
    const safeConfig = buildSystemConfig(badBuildings, [], makeEnvironment())
    expect(safeConfig.elec_demand_kw).toBe(0)
    expect(safeConfig.heat_demand_kw).toBe(0)
  })

  it('overlays stored canvas_state flags, nodeStates, and nodePositions over derived base config', () => {
    const savedPv = createDefaultNodeState({ capacity_kw: 99, pv_factor: 1.4, label: 'Custom PV' })
    const savedGrid = createDefaultNodeState({ power_contract_kw: 250 })
    const envWithCanvas = makeEnvironment({
      metadata: {
        canvas_state: {
          hasPv: false, // explicitly toggled off in stored state
          hasBess: true,
          hasHeatPump: false,
          hasBoiler: false,
          nodeStates: {
            pv: savedPv,
            grid: savedGrid,
          },
          nodePositions: {
            pv: { x: 10, y: 20 },
          },
        },
      },
    })

    const assets = [
      makeAsset({ asset_type: 'SOLAR_PV', capacity_kw: 50 }),
      makeAsset({ id: 2, asset_type: 'BOILER', capacity_kw: 80 }),
    ]

    const config = buildSystemConfig([makeBuilding()], assets, envWithCanvas)

    // Flags come from stored canvas_state
    expect(config.hasPv).toBe(false)
    expect(config.hasBess).toBe(true)
    expect(config.hasBoiler).toBe(false)
    // Demand still comes from current buildings
    expect(config.elec_demand_kw).toBe(20)
    // nodeStates merges derived + stored (stored overrides pv, preserves boiler, adds grid)
    expect(config.nodeStates.pv).toEqual(savedPv)
    expect(config.nodeStates.boiler.capacity_kw).toBe(80)
    expect(config.nodeStates.grid).toEqual(savedGrid)
    expect(config.nodePositions).toEqual({ pv: { x: 10, y: 20 } })
  })
})
