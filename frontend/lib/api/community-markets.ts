import { apiFetch } from '@/lib/api/core'

export type P2PMechanism = 'uniform' | 'pay_as_bid' | 'mcafee' | 'ptdf_lmp'
export type P2PTieBreaking = 'pro_rata' | 'deterministic_priority'
export type P2PSettlementRule = 'bilateral_k' | 'bid_ask_spread'

export type TariffType =
  | 'volumetric_net'
  | 'volumetric_gross'
  | 'non_coincident_capacity'
  | 'coincident_peak_capacity'
  | 'two_part'
  | 'ramsey'

export type TwoPartResidualBasis =
  | 'volumetric_net'
  | 'volumetric_gross'
  | 'non_coincident_capacity'
  | 'coincident_peak_capacity'

export type RamseyMode = 'harberger' | 'lerner'
export type RamseyVolumeBasis = 'volumetric_net' | 'volumetric_gross'

export interface EnvironmentParticipantHydration {
  participant_id: string
  building_id: number
  building_name: string
  building_type: string
  has_pv: boolean
  has_ev: boolean
  has_heat_pump: boolean
  pv_capacity_kw: number
  inferred_prosumer: boolean
}

export interface HydratedEnvironmentProvenance {
  environment_id: number
  environment_name: string
  country: string
  buildings_found: number
  assets_found: number
  hydrated_participant_count: number
  prosumer_count: number
  participants: EnvironmentParticipantHydration[]
}

// ─── P2P Double Auction (kWh per period) ─────────────────────────────────────

export interface P2PAgentInput {
  agent_id: string
  label?: string
  load_kwh: number[]
  generation_kwh: number[]
  bus_id?: string
  priority?: number
  bid_price_eur_per_kwh?: number | number[]
  ask_price_eur_per_kwh?: number | number[]
}

export interface P2PAuctionRequest {
  environment_id?: number
  agents: P2PAgentInput[]
  retail_price_eur_per_kwh: number | number[]
  feed_in_tariff_eur_per_kwh: number | number[]
  mechanism?: P2PMechanism
  k_factor?: number
  tie_breaking?: P2PTieBreaking
  settlement_rule?: P2PSettlementRule
  network?: Record<string, unknown>
  dt_hours?: number
  include_period_results?: boolean
  compare_all_mechanisms?: boolean
}

export interface P2PAgentSummary {
  agent_id: string
  label: string
  bus_id: string | null
  building_type: string | null
  has_pv: boolean | null
  has_ev: boolean | null
  has_heat_pump: boolean | null
  total_load_kwh: number
  total_generation_kwh: number
  behind_meter_self_consumption_kwh: number
  p2p_bought_kwh: number
  p2p_sold_kwh: number
  baseline_bill_eur: number
  p2p_bill_eur: number
  bill_savings_eur: number
  market_surplus_eur: number
}

export interface P2PInvariants {
  all_periods_volume_balanced: boolean
  all_periods_individually_rational: boolean
  all_periods_weakly_budget_balanced: boolean
  all_periods_zero_thermal_violations: boolean
  mechanism_is_dsic: boolean
  max_volume_imbalance_kwh: number
  max_thermal_violation_kwh: number
  min_platform_surplus_eur: number
}

export interface P2PPeriodResult {
  period: number
  cleared_volume_kwh: number
  platform_budget_surplus_eur: number
  congestion_rent_eur: number
  social_welfare_eur: number
}

export interface MechanismBenchmarkSummary {
  mechanism: P2PMechanism
  total_p2p_traded_kwh: number
  p2p_community_bill_eur: number
  community_bill_savings_eur: number
  community_bill_savings_pct: number
  total_social_welfare_eur: number
  total_platform_budget_surplus_eur: number
  p2p_self_sufficiency_pct: number
  savings_gini_index: number
  savings_jain_fairness_index: number
  mechanism_is_dsic: boolean
  trade_reduced_periods: number
}

export interface P2PAuctionResponse {
  mechanism: P2PMechanism
  horizon_periods: number
  dt_hours: number
  total_load_kwh: number
  total_generation_kwh: number
  total_behind_meter_self_consumption_kwh: number
  total_p2p_traded_kwh: number
  baseline_grid_import_kwh: number
  baseline_grid_export_kwh: number
  p2p_grid_import_kwh: number
  p2p_grid_export_kwh: number
  baseline_community_bill_eur: number
  p2p_community_bill_eur: number
  community_bill_savings_eur: number
  community_bill_savings_pct: number
  community_net_savings_including_platform_surplus_eur: number
  total_social_welfare_eur: number
  total_platform_budget_surplus_eur: number
  total_congestion_rent_eur: number
  baseline_self_sufficiency_pct: number
  p2p_self_sufficiency_pct: number
  self_sufficiency_gain_pct_pts: number
  local_trading_share_pct: number
  p2p_share_of_total_load_pct: number
  savings_gini_index: number
  savings_jain_fairness_index: number
  surplus_gini_index: number
  surplus_jain_fairness_index: number
  congested_periods: number
  trade_reduced_periods: number
  agent_summaries: P2PAgentSummary[]
  invariants: P2PInvariants
  period_results: P2PPeriodResult[] | null
  mechanism_comparison: MechanismBenchmarkSummary[] | null
  hydrated_from_environment: HydratedEnvironmentProvenance | null
}

// ─── Network Tariff Fairness & Cooperative Equity (kW units) ─────────────────

export interface TariffCustomerInput {
  customer_id: string
  label?: string
  load_kw: number[]
  pv_generation_kw?: number[]
  bess_net_kw?: number[]
  is_prosumer?: boolean
  contracted_capacity_kw?: number
  price_elasticity?: number
  marginal_cost_eur_per_kwh?: number
  annual_income_eur?: number
}

export interface CooperativeParamsInput {
  capacity_rate_eur_per_kw?: number
  import_rate_eur_per_kwh?: number
  export_credit_eur_per_kwh?: number
  fixed_coalition_cost_eur?: number
  compute_nucleolus?: boolean
}

export interface TariffFairnessRequest {
  environment_id?: number
  customers: TariffCustomerInput[]
  dso_revenue_requirement_eur: number
  dt_hours?: number
  benchmark_tariff?: TariffType
  tariff_types?: TariffType[]
  coincident_peak_top_k?: number
  use_bidirectional_peak?: boolean
  two_part_fixed_share?: number
  fixed_charge_per_customer_eur?: number
  two_part_residual_basis?: TwoPartResidualBasis
  ramsey_mode?: RamseyMode
  ramsey_volume_basis?: RamseyVolumeBasis
  reference_price_eur_per_kwh?: number
  atkinson_epsilon?: number
  include_cooperative_allocation?: boolean
  cooperative_params?: CooperativeParamsInput
}

export interface TariffScorecardRow {
  tariff_type: TariffType
  revenue_adequate: boolean
  revenue_residual_eur: number
  gini_coefficient: number
  jains_fairness_index: number
  theil_t_index: number
  atkinson_index: number
  kakwani_progressivity_index: number | null
  suits_progressivity_index: number | null
  regressivity_penalty: number
  cross_subsidy_to_prosumers_eur: number
  abs_cross_subsidy_eur: number
  cross_subsidy_pct_of_dso_revenue: number
  deadweight_loss_eur: number
  core_excess_penalty_eur: number
  is_in_core: boolean | null
  is_pareto_optimal: boolean
}

export interface TariffCustomerBill {
  customer_id: string
  is_prosumer: boolean
  bill_eur: number
  bill_share_pct: number
  effective_eur_per_net_kwh: number | null
  net_import_kwh: number
  gross_demand_kwh: number
  export_kwh: number
  non_coincident_peak_kw: number
  coincident_peak_kw: number
}

export interface TariffResultDetail {
  tariff_type: TariffType
  dso_revenue_requirement_eur: number
  total_collected_eur: number
  revenue_residual_eur: number
  revenue_adequate: boolean
  unit_rate: number | null
  unit_rate_units: string | null
  fixed_charge_per_customer_eur: number
  deadweight_loss_eur: number
  prosumer_total_bill_eur: number
  non_prosumer_total_bill_eur: number
  prosumer_bill_share_pct: number
  non_prosumer_bill_share_pct: number
  bills_by_customer_id: Record<string, number>
  customer_bills: TariffCustomerBill[]
}

export interface CooperativeSolutionBlock {
  allocation_eur: Record<string, number>
  allocation_vector: number[]
  epsilon_eur?: number
  core_stability?: {
    is_in_core: boolean
    max_excess_eur: number
  }
}

export interface CooperativeAllocationResult {
  player_ids: string[]
  player_count: number
  coalition_count: number
  grand_coalition_cost_eur: number
  standalone_total_cost_eur: number
  cooperation_savings_eur: number
  core_is_nonempty: boolean
  shapley: CooperativeSolutionBlock
  least_core: CooperativeSolutionBlock
  nucleolus: CooperativeSolutionBlock | null
}

export interface TariffFairnessResponse {
  dso_revenue_requirement_eur: number
  benchmark_tariff: TariffType
  all_revenue_adequate: boolean
  tariffs: Record<string, TariffResultDetail>
  scorecard: TariffScorecardRow[]
  pareto_objectives: string[]
  pareto_frontier: string[]
  dominated_tariffs: string[]
  cooperative_allocation: CooperativeAllocationResult | null
  customer_labels: Record<string, string>
  hydrated_from_environment: HydratedEnvironmentProvenance | null
}

// ─── API Functions ───────────────────────────────────────────────────────────

export function simulateP2PAuction(
  token: string,
  payload: P2PAuctionRequest,
): Promise<P2PAuctionResponse> {
  return apiFetch<P2PAuctionResponse>('/community-markets/p2p-auction', {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
  })
}

export function simulateTariffFairness(
  token: string,
  payload: TariffFairnessRequest,
): Promise<TariffFairnessResponse> {
  return apiFetch<TariffFairnessResponse>('/community-markets/tariff-fairness', {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
  })
}
