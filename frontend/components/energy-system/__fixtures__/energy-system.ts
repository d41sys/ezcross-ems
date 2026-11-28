import type { Asset, Building, LEC } from '@/lib/api'
import type { GridCanvasState } from '@/types/environment-metadata'
import { CURRENT_GRID_CANVAS_LAYOUT_VERSION } from '@/lib/environment-metadata'
import type { FlowLec, PlannerLiveSnapshot, SystemConfig } from '../flow-types'
import type { EnergyNodeData, EnergyNodeKind, NodeState } from '../types'

/**
 * Deterministic DigiRES fixtures for energy-system stories.
 * Scenario: "Amersfoort Vathorst" energy community (NL) — 6 buildings on one
 * LV feeder behind a 630 kVA MV/LV transformer, with rooftop PV, a community
 * BESS, heat pumps and a gas boiler back-up.
 */

export const noop = () => {}

export const ENVIRONMENT_ID = 42

// ── Guided planner (single-site system) ─────────────────────────────────────

const BASE_STATE: NodeState = {
  enabled: true,
  capacity_kw: 0,
  efficiency: 1,
  storage_kwh: 0,
  soc_min: 20,
  soc_max: 90,
  initial_soc: 50,
  end_soc: 50,
  charge_efficiency: 95,
  discharge_efficiency: 95,
  cycle_limit_per_day: 1,
  ramp_rate_kw: 0,
  power_contract_kw: 0,
}

export const NODE_STATES: Record<string, NodeState> = {
  grid: { ...BASE_STATE, label: 'Liander MV connection', power_contract_kw: 250 },
  pv: { ...BASE_STATE, capacity_kw: 180, pv_factor: 1, tilt_deg: 35, azimuth_deg: 180, label: 'Rooftop PV' },
  bess: {
    ...BASE_STATE,
    capacity_kw: 100,
    storage_kwh: 215,
    efficiency: 0.92,
    battery_scale: 1,
    battery_rate: 0.5,
    battery_use: 100,
    label: 'Community BESS',
  },
  heatPump: { ...BASE_STATE, capacity_kw: 60, efficiency: 3.8, label: 'Air-source heat pump' },
  boiler: { ...BASE_STATE, capacity_kw: 120, efficiency: 92, label: 'Gas boiler (back-up)' },
  elecDemand: { ...BASE_STATE, power_contract_kw: 145, label: 'Electricity demand' },
  heatDemand: { ...BASE_STATE, label: 'Space heating + DHW' },
}

export const SYSTEM_CONFIG: SystemConfig = {
  hasPv: true,
  hasBess: true,
  hasHeatPump: true,
  hasBoiler: true,
  heat_demand_kw: 95,
  elec_demand_kw: 145,
  nodeStates: NODE_STATES,
}

export const LIVE_SNAPSHOT: PlannerLiveSnapshot = {
  hasCompletedRun: true,
  pvGenerationKw: 126.4,
  batterySocPct: 68,
  buildingDemandKw: 138.2,
}

export const FLOW_LECS: FlowLec[] = [
  { id: 7, name: 'Vathorst Zuid LEC', building_ids: [101, 102, 103, 104], transformer_capacity_kw: 630 },
]

/** Build a fully-typed EnergyNodeData payload for a single node story. */
export function makeNodeData(kind: EnergyNodeKind, overrides: Partial<EnergyNodeData> = {}): EnergyNodeData {
  return {
    label: 'Asset',
    kind,
    enabled: true,
    capacity_kw: 0,
    efficiency: 1,
    storage_kwh: 0,
    heat_demand_kw: SYSTEM_CONFIG.heat_demand_kw,
    elec_demand_kw: SYSTEM_CONFIG.elec_demand_kw,
    live_data_available: false,
    live_pv_generation_kw: null,
    live_battery_soc_pct: null,
    live_building_demand_kw: null,
    onToggle: noop,
    onSelect: noop,
    ...overrides,
  }
}

// ── Grid canvas (multi-building network) ────────────────────────────────────

export const BUILDINGS: Building[] = [
  {
    id: 101,
    name: 'Vathorst Rijwoningen A',
    building_type: 'residential',
    floor_area_m2: 1450,
    num_floors: 3,
    construction_year: 2004,
    height_m: 9.5,
    latitude: 52.1932,
    longitude: 5.4401,
    is_energy_hub: false,
    connected_to_network: true,
    heating_demand_kwh_m2_yr: 78,
    cooling_demand_kwh_m2_yr: 4,
    electricity_demand_kwh_m2_yr: 34,
    environment_id: ENVIRONMENT_ID,
  },
  {
    id: 102,
    name: 'Appartementen De Laak',
    building_type: 'residential apartment',
    floor_area_m2: 3200,
    num_floors: 6,
    construction_year: 2012,
    height_m: 19,
    latitude: 52.1941,
    longitude: 5.4418,
    is_energy_hub: false,
    connected_to_network: true,
    heating_demand_kwh_m2_yr: 62,
    cooling_demand_kwh_m2_yr: 6,
    electricity_demand_kwh_m2_yr: 31,
    environment_id: ENVIRONMENT_ID,
  },
  {
    id: 103,
    name: 'Supermarkt Vathorst',
    building_type: 'commercial retail',
    floor_area_m2: 2100,
    num_floors: 1,
    construction_year: 2008,
    height_m: 7,
    latitude: 52.1925,
    longitude: 5.4432,
    is_energy_hub: true,
    connected_to_network: true,
    heating_demand_kwh_m2_yr: 55,
    cooling_demand_kwh_m2_yr: 38,
    electricity_demand_kwh_m2_yr: 145,
    environment_id: ENVIRONMENT_ID,
  },
  {
    id: 104,
    name: 'Basisschool De Horizon',
    building_type: 'commercial school',
    floor_area_m2: 1800,
    num_floors: 2,
    construction_year: 1998,
    height_m: 8,
    latitude: 52.1918,
    longitude: 5.4395,
    is_energy_hub: false,
    connected_to_network: true,
    heating_demand_kwh_m2_yr: 96,
    cooling_demand_kwh_m2_yr: 3,
    electricity_demand_kwh_m2_yr: 42,
    environment_id: ENVIRONMENT_ID,
  },
  {
    id: 105,
    name: 'Logistiek Centrum Hoef',
    building_type: 'industrial warehouse',
    floor_area_m2: 5400,
    num_floors: 1,
    construction_year: 2016,
    height_m: 12,
    latitude: 52.1901,
    longitude: 5.4466,
    is_energy_hub: false,
    connected_to_network: true,
    heating_demand_kwh_m2_yr: 41,
    cooling_demand_kwh_m2_yr: 12,
    electricity_demand_kwh_m2_yr: 88,
    environment_id: ENVIRONMENT_ID,
  },
  {
    id: 106,
    name: 'Kantoor Stadsring',
    building_type: 'office',
    floor_area_m2: 2600,
    num_floors: 4,
    construction_year: 2019,
    height_m: 15,
    latitude: 52.1896,
    longitude: 5.4441,
    is_energy_hub: false,
    connected_to_network: false,
    heating_demand_kwh_m2_yr: 38,
    cooling_demand_kwh_m2_yr: 22,
    electricity_demand_kwh_m2_yr: 72,
    environment_id: ENVIRONMENT_ID,
  },
]

export const ASSETS: Asset[] = [
  { id: 501, name: 'Rooftop PV A', asset_type: 'SOLAR_PV', capacity_kw: 48, storage_kwh: null, efficiency: 0.2, environment_id: ENVIRONMENT_ID, building_id: 101 },
  { id: 502, name: 'Heat pump A', asset_type: 'HEAT_PUMP', capacity_kw: 24, storage_kwh: null, efficiency: 3.6, environment_id: ENVIRONMENT_ID, building_id: 101 },
  { id: 503, name: 'Rooftop PV De Laak', asset_type: 'SOLAR_PV', capacity_kw: 62, storage_kwh: null, efficiency: 0.21, environment_id: ENVIRONMENT_ID, building_id: 102 },
  { id: 504, name: 'Collective heat pump', asset_type: 'HEAT_PUMP', capacity_kw: 80, storage_kwh: null, efficiency: 3.9, environment_id: ENVIRONMENT_ID, building_id: 102 },
  { id: 505, name: 'Community BESS', asset_type: 'BATTERY', capacity_kw: 100, storage_kwh: 215, efficiency: 0.92, environment_id: ENVIRONMENT_ID, building_id: 103 },
  { id: 506, name: 'Rooftop PV Supermarkt', asset_type: 'SOLAR_PV', capacity_kw: 150, storage_kwh: null, efficiency: 0.21, environment_id: ENVIRONMENT_ID, building_id: 103 },
  { id: 507, name: 'EV chargers', asset_type: 'EV_CHARGER', capacity_kw: 44, storage_kwh: null, efficiency: 0.95, environment_id: ENVIRONMENT_ID, building_id: 103 },
  { id: 508, name: 'Gas boiler school', asset_type: 'BOILER', capacity_kw: 120, storage_kwh: null, efficiency: 0.92, environment_id: ENVIRONMENT_ID, building_id: 104 },
  { id: 509, name: 'Warehouse PV', asset_type: 'SOLAR_PV', capacity_kw: 320, storage_kwh: null, efficiency: 0.21, environment_id: ENVIRONMENT_ID, building_id: 105 },
]

export const LECS: LEC[] = [
  {
    id: 7,
    name: 'Vathorst Zuid LEC',
    description: 'Residential + retail community on feeder VZ-03',
    transformer_capacity_kw: 630,
    topologies: {},
    environment_id: ENVIRONMENT_ID,
    building_ids: [101, 102, 103, 104],
    created_at: '2026-05-12T09:30:00Z',
    updated_at: '2026-09-18T14:05:00Z',
  },
  {
    id: 8,
    name: 'Hoef Business Park',
    description: 'Industrial prosumers sharing PV surplus',
    transformer_capacity_kw: 1000,
    topologies: {},
    environment_id: ENVIRONMENT_ID,
    building_ids: [105],
    created_at: '2026-06-02T11:00:00Z',
    updated_at: '2026-09-20T08:45:00Z',
  },
]

export const GRID_CANVAS_STATE: GridCanvasState = {
  version: 2,
  layoutVersion: CURRENT_GRID_CANVAS_LAYOUT_VERSION,
  buildingNodePositions: {},
  nodePositions: {},
  nodeSizes: {},
  customEdges: [],
  deletedEdgeIds: [],
  deletedNodeIds: [],
  expandedBuildingId: null,
  selectedTool: 'select',
  annotations: [],
  grid_scale_meters: 10,
  dismissed_suggestions: [],
}
