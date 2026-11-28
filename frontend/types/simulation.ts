export type SimulationScope = 'BUILDING' | 'LEC' | 'NETWORK'
export type AlgorithmType = 'RULE_BASED' | 'MILP' | 'MPC' | 'DISTRICT_MILP' | 'QMIX' | 'AUTO'

export interface Strategy {
  id: number
  name: string
  scenario_id: number
  scope: SimulationScope
  building_id: number | null
  lec_id: number | null
  algorithm: AlgorithmType
  parameters: Record<string, unknown> | null
  created_at: string
}
