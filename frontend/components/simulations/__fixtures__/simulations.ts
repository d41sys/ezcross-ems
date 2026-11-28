import type { Scenario } from '@/lib/api'

/** Deterministic simulation fixtures for environment #5 (mixed NL / SE / BE scenarios). */

export const ENV_ID = 5

export const scenarios: Scenario[] = [
  { id: 10, name: 'NL — Amsterdam-Noord baseline', environment_id: ENV_ID, created_at: '2026-05-02T08:00:00Z', updated_at: '2026-05-02T08:00:00Z' },
  { id: 11, name: 'SE — Uppsala heat pumps + 1 MWh BESS', environment_id: ENV_ID, created_at: '2026-05-10T08:00:00Z', updated_at: '2026-05-10T08:00:00Z' },
  { id: 12, name: 'BE — Gent-Zuid PV 450 kWp', environment_id: ENV_ID, created_at: '2026-05-18T08:00:00Z', updated_at: '2026-05-18T08:00:00Z' },
]

const strategiesByScenario: Record<number, { id: number; scenario_id: number; algorithm_type: string; scope: string }[]> = {
  10: [{ id: 101, scenario_id: 10, algorithm_type: 'RULE_BASED', scope: 'BUILDING' }],
  11: [{ id: 111, scenario_id: 11, algorithm_type: 'MILP', scope: 'LEC' }],
  12: [{ id: 121, scenario_id: 12, algorithm_type: 'MILP', scope: 'BUILDING' }],
}

const sim = (
  id: number,
  strategy_id: number,
  status: 'PENDING' | 'RUNNING' | 'COMPLETED' | 'FAILED',
  pv_factor: number,
  bess_factor: number,
  day: number,
  kpis: Record<string, number> | null,
) => ({
  id,
  strategy_id,
  status,
  pv_factor,
  bess_factor,
  horizon_hours: 168,
  sim_year: 2025,
  kpis,
  error_message: status === 'FAILED' ? 'Solver infeasible: grid limit 630 kW violated at hour 18' : null,
  created_at: `2026-06-${String(day).padStart(2, '0')}T09:00:00Z`,
})

const simulationsByStrategy: Record<number, ReturnType<typeof sim>[]> = {
  101: [
    sim(1001, 101, 'COMPLETED', 1, 1, 3, { self_consumption_rate: 0.712, self_sufficiency_rate: 0.438 }),
    sim(1002, 101, 'COMPLETED', 1.5, 1, 5, { self_consumption_rate: 0.664, self_sufficiency_rate: 0.521 }),
  ],
  111: [
    sim(1101, 111, 'COMPLETED', 1, 2, 8, { self_consumption_rate: 0.853, self_sufficiency_rate: 0.612 }),
    sim(1102, 111, 'RUNNING', 1.2, 2, 14, null),
  ],
  121: [
    sim(1201, 121, 'FAILED', 2, 0.5, 11, null),
    sim(1202, 121, 'PENDING', 1.5, 1.5, 15, null),
  ],
}

const idAfter = (url: string, segment: string) => Number(url.split(`/${segment}/`)[1]?.split('/')[0])

/** mockApi map for the list: key order matters (first substring match wins). */
export const simulationsMockApi = {
  [`/environments/${ENV_ID}/scenarios`]: scenarios,
  '/simulations': (url: string) => simulationsByStrategy[idAfter(url, 'strategies')] ?? [],
  '/strategies': (url: string) => strategiesByScenario[idAfter(url, 'scenarios')] ?? [],
}
