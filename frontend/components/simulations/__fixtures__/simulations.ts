import type { Building } from '@/lib/api'
import type { EnvironmentSimulationResponse, SimulationStatus } from '@/lib/api/generated/contract'

/** Deterministic simulation fixtures for environment #5 (mixed NL / SE / BE sites). */

export const ENV_ID = 5

const building = (id: number, name: string, building_type: string, floor_area_m2: number): Building => ({
  id,
  name,
  building_type,
  floor_area_m2,
  num_floors: 1,
  construction_year: null,
  height_m: null,
  latitude: null,
  longitude: null,
  is_energy_hub: false,
  connected_to_network: false,
  heating_demand_kwh_m2_yr: null,
  cooling_demand_kwh_m2_yr: null,
  electricity_demand_kwh_m2_yr: null,
  environment_id: ENV_ID,
})

const buildings = [
  building(1, 'Buikslotermeer school', 'EDUCATION', 2400),
  building(2, 'Uppsala campus hall', 'OFFICE', 5200),
  building(3, 'Gent-Zuid depot', 'INDUSTRIAL', 3100),
]

const sim = (
  id: number,
  name: string,
  building_name: string,
  status: SimulationStatus,
  pv_factor: number,
  bess_factor: number,
  day: number,
  kpis: Record<string, number> | null,
): EnvironmentSimulationResponse => ({
  id,
  name,
  building_id: buildings.find((item) => item.name === building_name)?.id ?? null,
  building_name,
  lec_id: null,
  lec_name: null,
  strategy_id: id,
  status,
  algorithm_used: status === 'COMPLETED' ? 'rule_based' : null,
  pv_factor,
  bess_factor,
  power_contract_kw: 100,
  horizon_hours: 168,
  sim_year: null,
  kpis,
  solve_time_s: status === 'COMPLETED' ? 0.4 : null,
  error_message: status === 'FAILED' ? 'Solver infeasible: grid limit 630 kW violated at hour 18' : null,
  started_at: null,
  completed_at: null,
  created_at: `2026-06-${String(day).padStart(2, '0')}T09:00:00Z`,
})

const simulations = [
  sim(1202, 'Gent-Zuid PV 450 kWp', 'Gent-Zuid depot', 'PENDING', 1.5, 1.5, 15, null),
  sim(1102, 'Uppsala heat pumps + 1 MWh BESS', 'Uppsala campus hall', 'RUNNING', 1.2, 2, 14, null),
  sim(1201, 'Gent-Zuid PV 900 kWp', 'Gent-Zuid depot', 'FAILED', 2, 0.5, 11, null),
  sim(1101, 'Uppsala 1 MWh BESS', 'Uppsala campus hall', 'COMPLETED', 1, 2, 8, { self_consumption_pct: 85.3, self_sufficiency_pct: 61.2 }),
  sim(1002, 'Amsterdam-Noord more PV', 'Buikslotermeer school', 'COMPLETED', 1.5, 1, 5, { self_consumption_pct: 66.4, self_sufficiency_pct: 52.1 }),
  sim(1001, 'Amsterdam-Noord baseline', 'Buikslotermeer school', 'COMPLETED', 1, 1, 3, { self_consumption_pct: 71.2, self_sufficiency_pct: 43.8 }),
]

/** mockApi map for the page and its dialog. */
export const simulationsMockApi = {
  [`/environments/${ENV_ID}/simulations`]: simulations,
  [`/environments/${ENV_ID}/buildings`]: buildings,
}
