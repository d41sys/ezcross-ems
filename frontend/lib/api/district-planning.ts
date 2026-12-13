import { apiFetch } from '@/lib/api/core'

export type DistrictDataSource =
  | 'database_environment'
  | 'database_environment_with_user_inputs'
  | 'user_supplied'
  | 'sample_preset'

export interface EnvironmentContextSummary {
  environment_id: number
  name: string
  country: string
  environment_type: string
  building_count: number
  asset_count: number
  lec_count: number
  total_pv_kw: number
  total_bess_kwh: number
  total_bess_kw: number
  total_chp_kw: number
}

// ─── 1. Project Finance & Bankability ────────────────────────────────────────

export interface ProjectFinanceStudyRequest {
  environment_id?: number | null
  is_sample_preset?: boolean
  capex_eur: number
  annual_opex_eur: number
  lifetime_years: number
  discount_rate: number
  energy_savings_eur?: number | null
  faas_revenue_eur?: number | null
  annual_revenue_eur?: number | null
  degradation_rate?: number
  escalation_rate?: number
  residual_value_eur?: number
  swing_pct?: number
  finance_rate?: number | null
  reinvestment_rate?: number | null
  debt_ratio?: number | null
  interest_rate?: number | null
  tenor_years?: number | null
  grace_years?: number
  min_dscr_covenant?: number
  annual_energy_kwh?: number | null
  baseline_capex_eur?: number | null
  baseline_annual_opex_eur?: number | null
  baseline_energy_savings_eur?: number | null
}

export interface ProjectFinanceRevenueStreams {
  energy_savings_eur: number | null
  faas_revenue_eur: number | null
  annual_revenue_eur: number
  streams_separated: boolean
}

export interface ProjectFinanceBaselineDelta {
  baseline_label: string
  baseline_npv_eur: number
  baseline_simple_payback_years: number | null
  baseline_discounted_payback_years: number | null
  baseline_irr: number | null
  npv_delta_eur: number
  payback_delta_years: number | null
  payback_delta_pct: number | null
  o1_payback_target_met: boolean | null
  irr_delta: number | null
}

export interface ProjectValuationResult {
  npv_eur: number
  irr: number | null
  mirr: number | null
  simple_payback_years: number | null
  discounted_payback_years: number | null
  profitability_index: number | null
  benefit_cost_ratio: number | null
  pv_inflows_eur: number
  pv_outflows_eur: number
  cumulative_cashflows_eur: number[]
  cumulative_discounted_cashflows_eur: number[]
  npv_reconciled: boolean
}

export interface DebtScheduleRow {
  year: number
  beginning_balance_eur: number
  interest_eur: number
  principal_eur: number
  debt_service_eur: number
  ending_balance_eur: number
  cfads_eur: number
  dscr: number | null
}

export interface ProjectDebtResult {
  loan_principal_eur: number
  equity_contribution_eur: number
  debt_ratio: number
  interest_rate: number
  tenor_years: number
  grace_years: number
  amortization_years: number
  annual_annuity_eur: number
  total_interest_eur: number
  total_principal_eur: number
  total_debt_service_eur: number
  ending_balance_eur: number
  principal_reconciled: boolean
  min_dscr: number | null
  avg_dscr: number | null
  llcr: number | null
  min_dscr_covenant: number
  bankable: boolean
  schedule: DebtScheduleRow[]
}

export interface TornadoSensitivityRow {
  driver: string
  base_value: number
  low_value: number
  high_value: number
  base_npv: number
  low_npv: number
  high_npv: number
  npv_swing_eur: number
}

export interface LcoeAndSensitivityResult {
  lcoe_eur_per_mwh: number | null
  lcoe_eur_per_kwh: number | null
  pv_total_cost_eur: number | null
  pv_opex_eur: number | null
  pv_residual_eur: number | null
  pv_energy_mwh: number | null
  total_undiscounted_energy_mwh: number | null
  base_npv_eur: number
  swing_pct: number
  tornado: TornadoSensitivityRow[]
}

export interface ProjectFinanceReconciliation {
  cashflow_sum_eur: number
  expected_net_cashflow_eur: number
  cashflow_reconciled: boolean
  npv_pv_identity_reconciled: boolean
  npv_valuation_vs_sensitivity_reconciled: boolean
  irr_residual_eur: number | null
  irr_reconciled: boolean
  debt_principal_reconciled: boolean
  all_checks_passed: boolean
}

export interface ProjectFinanceStudyResponse {
  data_source: DistrictDataSource
  environment_id: number | null
  environment_context: EnvironmentContextSummary | null
  hydration_notes: string[]
  revenue_streams: ProjectFinanceRevenueStreams
  baseline_delta: ProjectFinanceBaselineDelta
  inputs: Record<string, number | null>
  cashflows_eur: number[]
  operating_cashflows_eur: number[]
  annual_revenues_eur: number[]
  annual_opex_series_eur: number[]
  valuation: ProjectValuationResult
  debt: ProjectDebtResult | null
  lcoe_and_sensitivity: LcoeAndSensitivityResult
  reconciliation: ProjectFinanceReconciliation
}

// ─── 2. Microgrid Outage Resilience ──────────────────────────────────────────

export interface ResilienceBessConfig {
  capacity_kwh: number
  initial_soc?: number
  min_soc?: number
  max_soc?: number
  max_charge_kw?: number | null
  max_discharge_kw?: number | null
  charge_efficiency?: number
  discharge_efficiency?: number
}

export interface ResilienceGeneratorConfig {
  rated_kw: number
  min_load_kw?: number
  fuel_reserve_kwh_e?: number | null
  fuel_reserve_liters?: number | null
  kwh_per_liter?: number
}

export interface ReserveAssetInput {
  asset_id: string
  kind: 'bess' | 'chp' | 'generator' | 'pv'
  available_kw: number
  grid_forming?: boolean | null
  ramp_headroom_kw?: number | null
}

export interface OutageSimulationInput {
  critical_load_kw: number[]
  pv_available_kw?: number[] | null
  dt_hours?: number | null
  bess?: ResilienceBessConfig | null
  generator?: ResilienceGeneratorConfig | null
  voll_eur_per_kwh?: number | null
  include_timeseries?: boolean
}

export interface ReserveAssessmentInput {
  assets: ReserveAssetInput[]
  critical_load_kw: number
  pv_cloud_ramp_drop_kw?: number
  min_spinning_reserve_pct?: number
  min_grid_forming_units?: number
}

export interface OutageSweepInput {
  critical_load_kw: number[]
  pv_available_kw?: number[] | null
  outage_duration_hours: number
  dt_hours?: number | null
  stride?: number
  wrap_around?: boolean
}

export interface MicrogridResilienceStudyRequest {
  environment_id?: number | null
  is_sample_preset?: boolean
  outage: OutageSimulationInput
  reserve?: ReserveAssessmentInput | null
  sweep?: OutageSweepInput | null
  bess?: ResilienceBessConfig | null
  generator?: ResilienceGeneratorConfig | null
  voll_eur_per_kwh?: number
  dt_hours?: number
  min_sweep_survival_pct?: number
  min_partial_served_pct?: number
}

export interface MicrogridResilienceBaselineDelta {
  baseline_label: string
  baseline_hours_survived: number
  baseline_critical_load_served_pct: number
  baseline_unserved_energy_kwh: number
  baseline_voll_cost_eur: number
  hours_survived_delta: number
  critical_load_served_pct_delta: number
  unserved_energy_avoided_kwh: number
  voll_avoided_eur: number
}

export interface OutageDispatchTrace {
  critical_load_kw: number[]
  pv_to_load_kw: number[]
  bess_discharge_kw: number[]
  generator_to_load_kw: number[]
  unserved_kw: number[]
  soc_trace: number[] | null
}

export interface OutageResultSummary {
  outage_duration_hours: number
  dt_hours: number
  steps: number
  hours_survived: number
  survived_full_outage: boolean
  critical_load_served_pct: number
  total_critical_kwh: number
  served_kwh: number
  unserved_energy_kwh: number
  pv_to_load_kwh: number
  bess_discharged_kwh: number
  generator_to_load_kwh: number
  voll_avoided_eur: number
  voll_cost_eur: number
  energy_balance_closed: boolean
  bess_balance_closed: boolean
  fuel_balance_closed: boolean
  unserved_kw?: number[]
  soc_trace?: number[]
}

export interface OutageSweepResult {
  windows_evaluated: number
  outage_duration_hours: number
  survived_count: number
  survival_probability_pct: number
  mean_hours_survived: number
  p10_hours_survived: number
  p50_hours_survived: number
  p90_hours_survived: number
  worst_start_step: number
  worst_unserved_kwh: number
  expected_voll_avoided_eur: number
  all_energy_balances_closed: boolean
}

export interface ReserveContingencyRow {
  outaged_asset_id: string
  outaged_kind: string
  outaged_available_kw: number
  outaged_grid_forming: boolean
  available_dispatchable_kw: number
  grid_forming_units: number
  reserve_margin_kw: number
  reserve_shortfall_kw: number
  ramp_margin_kw: number
  capacity_adequate: boolean
  ramp_adequate: boolean
  grid_forming_adequate: boolean
  adequate: boolean
}

export interface ReserveAssessmentResult {
  critical_load_kw: number
  required_capacity_kw: number
  n0_available_dispatchable_kw: number
  n0_grid_forming_units: number
  n0_reserve_margin_kw: number
  n0_adequate: boolean
  n1_adequate: boolean
  n1_grid_forming_adequate: boolean
  n1_worst_reserve_margin_kw: number
  binding_contingency_asset_id: string | null
  contingencies: ReserveContingencyRow[]
}

export interface ResilienceAuditReceipt {
  standard_references: string[]
  energy_balance_closed: boolean
  bess_balance_closed: boolean
  fuel_balance_closed: boolean
  sweep_evaluated: boolean
  sweep_energy_balances_closed: boolean | null
  checks: Record<string, boolean | null>
  reasons: string[]
}

export interface MicrogridResilienceStudyResponse {
  data_source: DistrictDataSource
  environment_id: number | null
  environment_context: EnvironmentContextSummary | null
  hydration_notes: string[]
  verdict: 'RESILIENT' | 'PARTIAL' | 'AT_RISK'
  baseline_delta: MicrogridResilienceBaselineDelta
  dispatch_trace: OutageDispatchTrace | null
  outage: OutageResultSummary
  sweep: OutageSweepResult | null
  reserve: ReserveAssessmentResult
  audit: ResilienceAuditReceipt
}

// ─── 3. EU RED II / III LEC Energy Sharing ───────────────────────────────────

export type AllocationKeyType = 'static' | 'dynamic_proportional' | 'priority_weighted'

export interface LecMemberProfileInput {
  member_id: string
  demand_kwh: number[]
  generation_kwh?: number[] | null
  static_share?: number | null
  priority_tier?: number | null
}

export interface LecEnergySharingStudyRequest {
  environment_id?: number | null
  is_sample_preset?: boolean
  members?: LecMemberProfileInput[] | null
  community_generation_kwh?: number[] | null
  key_type?: AllocationKeyType
  retail_import_eur_per_kwh: number | number[]
  feed_in_eur_per_kwh: number | number[]
  community_sharing_eur_per_kwh?: number | number[] | null
  local_grid_fee_discount_eur_per_kwh?: number | number[]
  include_shapley?: boolean
  shapley_seed?: number
  shapley_samples?: number
}

export interface LecEnergySharingBaselineDelta {
  baseline_label: string
  standalone_total_bill_eur: number
  community_total_bill_eur: number
  community_savings_eur: number
  community_savings_pct: number | null
  grid_import_reduction_kwh: number
  self_consumption_gain_kwh: number
  individually_rational: boolean
}

export interface LecSettledMemberRow {
  member_id: string
  standalone_bill_eur: number
  community_bill_eur: number
  savings_eur: number
  community_asset_dividend_eur: number
  allocated_kwh: number
  shared_export_kwh: number
  participated_shared_kwh: number
  demand_kwh: number
  savings_per_kwh_eur: number
  individually_rational: boolean
}

export interface LecSettlementResult {
  key_type: AllocationKeyType
  horizon_steps: number
  members: LecSettledMemberRow[]
  total_standalone_bill_eur: number
  total_community_bill_eur: number
  sum_member_savings_eur: number
  total_community_savings_eur: number
  total_community_asset_dividend_eur: number
  individually_rational: boolean
  reconciliation: {
    conserved: boolean
    savings_conserved: boolean
    bill_delta_conserved: boolean
    member_bill_diff_consistent: boolean
    savings_residual_eur: number
  }
}

export interface LecShapleyResult {
  method: 'exact' | 'monte_carlo'
  member_count: number
  grand_coalition_surplus_eur: number
  sum_shapley_values_eur: number
  shapley_values_eur: Record<string, number>
  axioms: {
    efficiency_satisfied: boolean
    efficiency_residual_eur: number
    individually_rational: boolean
    core_stable: boolean | null
    max_core_violation_eur: number | null
    most_blocking_coalition: string[] | null
  }
}

export interface LecFairnessResult {
  member_count: number
  total_savings_eur: number
  jain_index_savings: number
  gini_savings: number
  jain_index_savings_per_kwh: number | null
  gini_savings_per_kwh: number | null
}

export interface LecConservationReceipt {
  energy_conserved: boolean
  financial_conserved: boolean
  individually_rational: boolean
  shapley_efficiency_satisfied: boolean | null
  shapley_individually_rational: boolean | null
  shapley_core_stable: boolean | null
  all_conservation_checks_passed: boolean
}

export interface LecEnergySharingStudyResponse {
  data_source: DistrictDataSource
  environment_id: number | null
  environment_context: EnvironmentContextSummary | null
  hydration_notes: string[]
  key_type: AllocationKeyType
  horizon_steps: number
  baseline_delta: LecEnergySharingBaselineDelta
  allocation: {
    key_type: AllocationKeyType
    horizon_steps: number
    community: {
      total_pool_kwh_sum: number
      total_net_demand_kwh_sum: number
      total_allocated_kwh_sum: number
      total_grid_export_kwh_sum: number
      total_grid_import_kwh_sum: number
      self_sufficiency_ratio: number
      pool_utilization_ratio: number
    }
    energy_balance: {
      conserved: boolean
    }
  }
  settlement: LecSettlementResult
  shapley: LecShapleyResult | null
  fairness: LecFairnessResult
  shapley_comparison: {
    settlement_minus_shapley_eur: Record<string, number>
    max_abs_deviation_eur: number
    l1_deviation_eur: number
    shapley_jain_index: number
    shapley_gini: number
  } | null
  conservation_receipt: LecConservationReceipt
}

// ─── API Functions ───────────────────────────────────────────────────────────

export function evaluateDistrictProjectFinance(
  token: string,
  payload: ProjectFinanceStudyRequest,
): Promise<ProjectFinanceStudyResponse> {
  return apiFetch<ProjectFinanceStudyResponse>('/district-planning/project-finance', {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
  })
}

export function evaluateDistrictMicrogridResilience(
  token: string,
  payload: MicrogridResilienceStudyRequest,
): Promise<MicrogridResilienceStudyResponse> {
  return apiFetch<MicrogridResilienceStudyResponse>('/district-planning/microgrid-resilience', {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
  })
}

export function evaluateDistrictLecEnergySharing(
  token: string,
  payload: LecEnergySharingStudyRequest,
): Promise<LecEnergySharingStudyResponse> {
  return apiFetch<LecEnergySharingStudyResponse>('/district-planning/lec-energy-sharing', {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
  })
}
