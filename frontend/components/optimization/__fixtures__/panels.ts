import type { AlgorithmComparisonResponse, AlgorithmResult } from '@/lib/api/algorithm-comparison'
import type { ComplianceReport } from '@/lib/api/compliance'
import type { ShapSummaryResponse } from '@/lib/api/explanations'
import type { ParameterComparison } from '../parameter-diff-view'

/** Deterministic fixtures for optimization panel stories (simulation #42, Gent-Zuid LEC, BE). */

export const SIMULATION_ID = 42

const hourlyCost = (base: number, swing: number) =>
  Array.from({ length: 24 }, (_, h) => Number((base + swing * Math.sin(((h - 7) / 24) * 2 * Math.PI)).toFixed(2)))

const result = (overrides: Partial<AlgorithmResult> & Pick<AlgorithmResult, 'name' | 'status'>): AlgorithmResult => ({
  solve_time_s: null,
  cost_eur: null,
  grid_import_kwh: null,
  grid_export_kwh: null,
  self_consumption_pct: null,
  self_sufficiency_pct: null,
  peak_import_kw: null,
  violations: null,
  rank: null,
  error: null,
  metadata: {},
  ...overrides,
})

export const algorithmResults: AlgorithmResult[] = [
  result({
    name: 'milp',
    status: 'optimal',
    rank: 1,
    cost_eur: 1824.37,
    solve_time_s: 42.61,
    violations: 0,
    grid_import_kwh: 9120,
    grid_export_kwh: 2410,
    self_consumption_pct: 81.4,
    self_sufficiency_pct: 64.2,
    peak_import_kw: 480,
    metadata: { hourly_cost_eur: hourlyCost(76, 28) },
  }),
  result({
    name: 'sac',
    status: 'feasible',
    rank: 2,
    cost_eur: 1902.11,
    solve_time_s: 8.34,
    violations: 1,
    self_consumption_pct: 78.9,
    self_sufficiency_pct: 61.7,
    metadata: { hourly_cost_eur: hourlyCost(79, 31) },
  }),
  result({
    name: 'ppo',
    status: 'feasible',
    rank: 3,
    cost_eur: 1947.8,
    solve_time_s: 6.02,
    violations: 2,
    self_consumption_pct: 76.3,
    self_sufficiency_pct: 59.8,
    metadata: { hourly_cost_eur: hourlyCost(81, 33) },
  }),
  result({
    name: 'rule_based',
    status: 'fallback',
    rank: 4,
    cost_eur: 2163.05,
    solve_time_s: 0.41,
    violations: 0,
    self_consumption_pct: 70.2,
    self_sufficiency_pct: 52.1,
    metadata: { hourly_cost_eur: hourlyCost(90, 36) },
  }),
  result({ name: 'qmix', status: 'error', error: 'Policy checkpoint not found for 18-asset topology' }),
]

export const comparisonResponse: AlgorithmComparisonResponse = {
  simulation_id: SIMULATION_ID,
  algorithms: algorithmResults,
  problem_summary: { horizon_hours: 24, num_assets: 18, grid_limit_kw: 630 },
}

export const AVAILABLE_ALGORITHMS = ['rule_based', 'milp', 'sac', 'ppo', 'qmix', 'hybrid_milp']

export const complianceReport: ComplianceReport = {
  report_id: 'CR-2026-0042-BE',
  simulation_id: SIMULATION_ID,
  generated_at: '2026-06-15T09:30:00Z',
  algorithm_summary: {
    algorithm_used: 'MILP (HiGHS)',
    algorithm_type: 'Mathematical programming',
    objective: 'Minimise total energy cost',
    total_cost_eur: 1824.37,
    solve_time_s: 42.61,
    violations: 0,
    status: 'completed',
  },
  shap_summary: {
    available: true,
    method: 'KernelExplainer',
    disclaimer: 'Feature importance indicates correlation strength, not causation.',
    top_features: [
      { name: 'Day-ahead price (€/MWh)', shap_value: 0.4127 },
      { name: 'PV forecast (kW)', shap_value: -0.3312 },
      { name: 'Outdoor temperature (°C)', shap_value: 0.2184 },
      { name: 'BESS state of charge (%)', shap_value: -0.1561 },
    ],
  },
  extracted_rules: {
    available: true,
    total_rules: 3,
    fidelity_score: 0.934,
    rules: [
      { if: 'day-ahead price > 145 €/MWh AND BESS SoC > 40%', then: 'discharge BESS at 250 kW', confidence: 0.96 },
      { if: 'PV surplus > 120 kW', then: 'charge BESS, pre-heat buffer tank', confidence: 0.91 },
      { if: 'outdoor temperature < -2 °C', then: 'run heat pumps at 80% before 07:00', confidence: 0.84 },
    ],
  },
  override_history: {
    available: true,
    total_overrides: 2,
    human_oversight_active: true,
    overrides: [
      {
        timestamp: '2026-06-14T17:05:00Z',
        user: 'j.devos@gent-zuid.be',
        original_decision: 'Discharge BESS 250 kW',
        action: 'Hold BESS at 60% SoC',
        reason: 'Reserve capacity for evening frequency containment bid',
      },
      {
        timestamp: '2026-06-15T06:40:00Z',
        user: 'a.peeters@gent-zuid.be',
        original_decision: 'Heat pump setpoint 45 °C',
        action: 'Heat pump setpoint 50 °C',
        reason: 'School building occupancy earlier than forecast',
      },
    ],
  },
  compliance_checklist: {
    regulation: 'EU AI Act (2024/1689)',
    risk_category: 'High risk — critical infrastructure',
    certification_status: 'in_review',
    last_review_date: '2026-06-01',
    checks: [
      { requirement: 'Art. 9 — Risk management system', status: 'completed', details: 'Grid-limit and SoC constraints validated in 1,000 Monte-Carlo runs' },
      { requirement: 'Art. 12 — Record-keeping', status: 'completed', details: 'All dispatch decisions logged with state snapshot' },
      { requirement: 'Art. 13 — Transparency', status: 'completed', details: 'SHAP summary and extracted rules available' },
      { requirement: 'Art. 14 — Human oversight', status: 'completed', details: 'Override workflow active, 2 overrides this week' },
      { requirement: 'Art. 15 — Accuracy & robustness', status: 'pending', details: 'PV forecast MAPE 11.8% — target ≤ 10%' },
      { requirement: 'Art. 17 — Quality management', status: 'failed', details: 'Model card for SAC policy missing' },
    ],
  },
}

export const shapSummary: ShapSummaryResponse = {
  simulation_id: SIMULATION_ID,
  algorithm: 'milp',
  num_hours_explained: 24,
  total_computation_time_s: 18.42,
  created_at: '2026-06-15T09:12:00Z',
  feature_summary: [
    { feature_name: 'Day-ahead price (€/MWh)', mean_importance: 0.3812, std_importance: 0.041, rank: 1 },
    { feature_name: 'PV forecast (kW)', mean_importance: -0.2976, std_importance: 0.052, rank: 2 },
    { feature_name: 'Outdoor temperature (°C)', mean_importance: 0.1943, std_importance: 0.033, rank: 3 },
    { feature_name: 'BESS state of charge (%)', mean_importance: -0.1422, std_importance: 0.029, rank: 4 },
    { feature_name: 'Heat demand forecast (kWh)', mean_importance: 0.1105, std_importance: 0.021, rank: 5 },
    { feature_name: 'Grid tariff band', mean_importance: 0.0648, std_importance: 0.012, rank: 6 },
  ],
}

export const hourExplanation = (hour: number, confidence: number) => ({
  hour,
  explanation:
    `At ${String(hour).padStart(2, '0')}:00 the day-ahead price peaks at 162 €/MWh, so the optimizer discharges the 1 MWh BESS at 250 kW ` +
    'and defers heat pump operation to the pre-heated buffer tank, cutting grid import by 38%.',
  template_used: 'price_arbitrage_discharge',
  confidence,
  level: 'simple',
  state_snapshot: { price: 162, soc: 0.72, action: 'discharge', grid_import: 112, grid_export: 0 },
})

export const parameterComparisons: ParameterComparison[] = [
  { parameter: 'bess_capacity_kwh', values: { milp: 1000, sac: 1000, ppo: 500 }, unit: 'kWh' },
  { parameter: 'pv_peak_kwp', values: { milp: 450, sac: 450, ppo: 300 }, unit: 'kWp' },
  { parameter: 'grid_limit_kw', values: { milp: 630, sac: 630, ppo: 630 }, unit: 'kW' },
  { parameter: 'heat_pump_cop', values: { milp: 3.4, sac: 3.4, ppo: 3.4 } },
  { parameter: 'discount_factor', values: { sac: 0.99, ppo: 0.995 } },
  { parameter: 'solver', values: { milp: 'HiGHS', sac: 'SB3', ppo: 'SB3' } },
]
