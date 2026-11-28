import type { AlgorithmData } from '../overlaid-time-series-chart'
import type { HeatmapDataPoint } from '../dispatch-heatmap'
import type { ParetoPoint } from '../pareto-frontier-plot'

/** Deterministic fixtures for the optimization chart stories (Amsterdam-Noord LEC). */

const round = (value: number, digits = 1) => Number(value.toFixed(digits))

export const DISPATCH_ASSETS = ['PV 450 kWp', 'BESS 1 MWh', 'Heat pump 200 kW', 'Grid connection']

export const dispatchHeatmapData: HeatmapDataPoint[] = Array.from({ length: 24 }, (_, hour) => {
  const solar = Math.max(0, Math.sin(((hour - 6) / 12) * Math.PI)) * 380
  const heat = -(120 + 60 * Math.cos((hour / 24) * 2 * Math.PI))
  const battery = hour >= 10 && hour <= 14 ? -180 : hour >= 17 && hour <= 21 ? 220 : 0
  const grid = -(solar + heat + battery) * 0.6
  return [
    { hour, asset: DISPATCH_ASSETS[0], value: round(solar) },
    { hour, asset: DISPATCH_ASSETS[1], value: round(battery) },
    { hour, asset: DISPATCH_ASSETS[2], value: round(heat) },
    { hour, asset: DISPATCH_ASSETS[3], value: round(grid) },
  ]
}).flat()

export const paretoPoints: ParetoPoint[] = [
  { algorithm: 'MILP (HiGHS)', cost_eur: 18240, runtime_s: 42.6, emissions_kg: 11820, is_dominated: false },
  { algorithm: 'MILP (Gurobi)', cost_eur: 18110, runtime_s: 58.1, emissions_kg: 11790, is_dominated: false },
  { algorithm: 'Genetic (NSGA-II)', cost_eur: 18920, runtime_s: 12.4, emissions_kg: 11210, is_dominated: false },
  { algorithm: 'PSO', cost_eur: 19480, runtime_s: 6.8, emissions_kg: 12040, is_dominated: false },
  { algorithm: 'Rule-based', cost_eur: 21630, runtime_s: 0.4, emissions_kg: 13560, is_dominated: false },
  { algorithm: 'RL (PPO)', cost_eur: 19950, runtime_s: 9.2, emissions_kg: 12380, is_dominated: true },
  { algorithm: 'Simulated annealing', cost_eur: 20310, runtime_s: 15.7, emissions_kg: 12610, is_dominated: true },
  { algorithm: 'MPC 24h', cost_eur: 18760, runtime_s: 71.3, emissions_kg: 11940, is_dominated: true },
  { algorithm: 'Greedy dispatch', cost_eur: 22480, runtime_s: 1.9, emissions_kg: 13920, is_dominated: true },
]

export const HOURS_24 = Array.from({ length: 24 }, (_, i) => i)

const loadCurve = (offset: number, amplitude: number, phase: number) =>
  HOURS_24.map((h) => round(offset + amplitude * Math.sin(((h - phase) / 24) * 2 * Math.PI) + 25 * Math.cos(h / 3)))

const withBand = (data: number[], spread: number): Pick<AlgorithmData, 'ci_upper' | 'ci_lower'> => ({
  ci_upper: data.map((v) => round(v + spread)),
  ci_lower: data.map((v) => round(v - spread)),
})

const baseline = loadCurve(620, 180, 6)
const milp = loadCurve(540, 120, 7)
const genetic = loadCurve(560, 135, 7)
const pso = loadCurve(575, 150, 6.5)
const rl = loadCurve(590, 160, 6)

/* No explicit colours: the chart assigns token-palette colours by position. */
/** Empty `color` → the chart's own palette by position. */
export const algorithmSeries: AlgorithmData[] = [
  { name: 'baseline', color: '', data: baseline, ...withBand(baseline, 40) },
  { name: 'MILP', color: '', data: milp, ...withBand(milp, 25) },
  { name: 'genetic_algorithm', color: '', data: genetic, ...withBand(genetic, 35) },
  { name: 'PSO', color: '', data: pso, ...withBand(pso, 38) },
  { name: 'RL_PPO', color: '', data: rl, ...withBand(rl, 45) },
]

export const shapFeatureImportance: Record<string, number> = {
  'Day-ahead price (€/MWh)': 0.4127,
  'PV forecast (kW)': -0.3312,
  'Outdoor temperature (°C)': 0.2184,
  'BESS state of charge (%)': -0.1561,
  'Heat demand forecast (kWh)': 0.1208,
  'Grid tariff band': 0.0874,
  'Hour of day': 0.0512,
  'Wind speed (m/s)': -0.0336,
}

export const shapTopFeatures = Object.keys(shapFeatureImportance).slice(0, 5)

export const p2pLecs = [
  { lec_id: 'lec-ams', name: 'Amsterdam', total_generation_kw: 820, total_consumption_kw: 640, net_position_kw: 180 },
  { lec_id: 'lec-utr', name: 'Utrecht', total_generation_kw: 410, total_consumption_kw: 405, net_position_kw: 5 },
  { lec_id: 'lec-ght', name: 'Gent', total_generation_kw: 300, total_consumption_kw: 300, net_position_kw: 0 },
  { lec_id: 'lec-mal', name: 'Malmö', total_generation_kw: 260, total_consumption_kw: 266, net_position_kw: -6 },
  { lec_id: 'lec-rtd', name: 'Rotterdam', total_generation_kw: 380, total_consumption_kw: 560, net_position_kw: -180 },
]

export const p2pTransactions = [
  { from_lec_id: 'lec-ams', to_lec_id: 'lec-rtd', energy_kwh: 142.5, price_per_kwh: 0.118, total_price: 16.82 },
  { from_lec_id: 'lec-ams', to_lec_id: 'lec-mal', energy_kwh: 24.0, price_per_kwh: 0.121, total_price: 2.9 },
  { from_lec_id: 'lec-utr', to_lec_id: 'lec-rtd', energy_kwh: 38.2, price_per_kwh: 0.115, total_price: 4.39 },
  { from_lec_id: 'lec-ght', to_lec_id: 'lec-mal', energy_kwh: 6.4, price_per_kwh: 0.109, total_price: 0.7 },
]
