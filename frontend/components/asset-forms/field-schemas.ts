import type { NodeState } from '@/components/energy-system/types'

export type NumericNodeStateKey = {
  [K in keyof NodeState]-?: NodeState[K] extends number | undefined ? K : never
}[keyof NodeState]

export interface FieldDef {
  key: NumericNodeStateKey
  label: string
  unit: string
  min: number
  max: number
  step: number
  hint?: string
}

export const ASSET_FIELDS: Partial<Record<string, FieldDef[]>> = {
  pvNode: [],
  bessNode: [
    { key: 'cycle_limit_per_day', label: 'Cycle', unit: '', min: 0, max: 10, step: 1 },
    { key: 'storage_kwh', label: 'Battery capacity', unit: 'kWh', min: 0, max: 10000, step: 1 },
    { key: 'battery_use', label: 'Power use', unit: '%', min: 0, max: 100, step: 1 },
    { key: 'initial_soc', label: 'Initial SoC', unit: '%', min: 0, max: 100, step: 1 },
    { key: 'soc_max', label: 'SoC max', unit: '%', min: 0, max: 100, step: 1 },
    { key: 'soc_min', label: 'SoC min', unit: '%', min: 0, max: 100, step: 1 },
    { key: 'end_soc', label: 'SoC last', unit: '%', min: 0, max: 100, step: 1 },
    { key: 'battery_rate', label: 'Pess limit', unit: 'kW', min: 0, max: 2000, step: 1 },
    { key: 'ramp_rate_kw', label: 'Pess ramp', unit: 'kW/time-step', min: 0, max: 2000, step: 0.1 },
    { key: 'charge_efficiency', label: 'Efficiency charge', unit: '%', min: 0, max: 100, step: 1 },
    { key: 'discharge_efficiency', label: 'Efficiency discharge', unit: '%', min: 0, max: 100, step: 1 },
  ],
  heatPumpNode: [
    { key: 'capacity_kw', label: 'Thermal output', unit: 'kW', min: 1, max: 2000, step: 1 },
    { key: 'efficiency', label: 'COP (heat)', unit: '', min: 1.5, max: 7, step: 0.1, hint: 'Coefficient of performance' },
    { key: 'ramp_rate_kw', label: 'Ramp rate', unit: 'kW', min: 0, max: 2000, step: 1 },
  ],
  boilerNode: [
    { key: 'capacity_kw', label: 'Rated output', unit: 'kW', min: 1, max: 2000, step: 1 },
    { key: 'efficiency', label: 'Efficiency', unit: '%', min: 60, max: 100, step: 1 },
  ],
  electricityDemandNode: [
    { key: 'power_contract_kw', label: 'Capacity contract', unit: 'kW', min: 0, max: 100000, step: 1 },
  ],
  evChargerNode: [
    { key: 'capacity_kw', label: 'Charger capacity', unit: 'kW', min: 1, max: 350, step: 1 },
  ],
}
