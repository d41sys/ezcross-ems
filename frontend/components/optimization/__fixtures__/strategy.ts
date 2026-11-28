import type { Building } from '@/lib/api/environments'
import type { Strategy } from '@/types/simulation'

/** Deterministic fixtures for strategy / what-if / recommendation stories (Uppsala-Östra LEC, SE). */

export const SCENARIO_ID = 7

const building = (id: number, name: string, building_type: string, floor_area_m2: number): Building => ({
  id,
  name,
  building_type,
  floor_area_m2,
  num_floors: 4,
  construction_year: 1978,
  height_m: 13.5,
  latitude: 59.8586,
  longitude: 17.6389,
  is_energy_hub: id === 1,
  connected_to_network: true,
  heating_demand_kwh_m2_yr: 118,
  cooling_demand_kwh_m2_yr: 6,
  electricity_demand_kwh_m2_yr: 42,
  environment_id: 3,
})

export const buildings: Building[] = [
  building(1, 'Kvarteret Svanen — heat pump hub', 'residential', 4820),
  building(2, 'Östra skolan', 'school', 3150),
  building(3, 'ICA Supermarket Gränby', 'retail', 2200),
]

export const lecs = [
  { id: 11, name: 'Uppsala-Östra LEC (SE)' },
  { id: 12, name: 'Amsterdam-Noord LEC (NL)' },
  { id: 13, name: 'Gent-Zuid LEC (BE)' },
]

export const createdStrategy: Strategy = {
  id: 301,
  name: 'Building MILP Optimisation',
  scenario_id: SCENARIO_ID,
  scope: 'BUILDING',
  building_id: 1,
  lec_id: null,
  algorithm: 'MILP',
  parameters: { soc_min: 0.2, soc_max: 0.9, initial_soc: 0.5 },
  created_at: '2026-06-15T10:00:00Z',
}

export const whatIfBaseScenario = {
  batteryCapacityKwh: 13.5,
  pvCapacityKwp: 8,
  totalCostEur: 1240.6,
  gridImportKwh: 4120.4,
  gridExportKwh: 1380.2,
  selfSufficiencyPct: 58.3,
}

export const counterfactualResult = {
  id: 91,
  simulation_id: 42,
  original_params: { battery_capacity_kwh: 13.5, pv_capacity_kwp: 8 },
  counterfactual_params: { battery_capacity_kwh: 20, pv_capacity_kwp: 12 },
  original_cost: 1240.6,
  counterfactual_cost: 1068.25,
  cost_delta: -172.35,
  cost_delta_pct: -13.9,
  kpi_deltas: { grid_import_kwh: -612.8, grid_export_kwh: 214.5, self_sufficiency_pct: 9.4 },
  created_at: '2026-06-15T10:12:00Z',
}

export const recommendation = {
  algorithm: 'milp',
  confidence: 0.87,
  rationale:
    '18 assets with linear constraints and a 24 h horizon: MILP reaches a proven optimum within 60 s. ' +
    'RL policies were trained on a smaller topology and would need retraining for the new 1 MWh BESS.',
  simulation_id: 42,
}
