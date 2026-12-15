import { apiFetch } from '@/lib/api/core'

export type ConductorPresetName =
  | 'drake_795_acsr'
  | 'drake_795_acsr_new'
  | 'hawk_477_acsr'
  | 'cardinal_954_acsr'

export type TransformerCoolingMode = 'ONAN' | 'ONAF' | 'OFAF' | 'ODAF'
export type TransformerInsulationType = 'thermally_upgraded' | 'non_thermally_upgraded'
export type LoadSharingMode = 'impedance' | 'optimal_thermal' | 'optimal_loss'
export type SubstationComplianceMode = 'n_minus_1' | 'n_minus_0'
export type ApfControlMode = 'proportional' | 'k_factor_priority'

export interface EnvironmentHydrationProvenance {
  environment_id: number
  environment_name: string
  country: string
  lec_count: number
  total_lec_transformer_mva: number | null
  battery_count: number
  total_battery_power_mw: number | null
  total_battery_energy_mwh: number | null
  solar_pv_count: number
  total_solar_pv_mw: number | null
  hydrated_fields: string[]
}

// ─── 1. Substation CapEx Deferral (IEC 60076-7 + N-1) ───────────────────────

export interface TransformerSpecInput {
  id: string
  rated_mva: number
  impedance_pu?: number
  cooling_mode?: TransformerCoolingMode
  insulation_type?: TransformerInsulationType
  insulation_life_hours?: number
  no_load_loss_kw?: number | null
  load_loss_kw?: number | null
}

export interface BessSpecInput {
  energy_capacity_mwh: number
  max_power_mw: number
  charge_efficiency?: number
  discharge_efficiency?: number
  soc_min_fraction?: number
  soc_max_fraction?: number
  soc_init_fraction?: number
  cyclic_soc?: boolean
  degradation_cost_eur_per_mwh?: number
  annual_degradation_rate?: number
}

export interface SubstationEconomicsInput {
  upgrade_capex_eur: number
  load_growth_cagr?: number
  planning_horizon_years?: number
  discount_rate?: number
  bess_capex_eur_per_mwh?: number
  bess_capex_eur_per_mw?: number
  bess_fixed_capex_eur?: number
  bess_opex_eur_per_mw_year?: number
  bess_lifetime_years?: number | null
  transformer_replacement_cost_eur?: number | null
}

export interface SubstationDeferralRequest {
  environment_id?: number | null
  transformers?: TransformerSpecInput[] | null
  load_mw: number[]
  reactive_mvar?: number[] | null
  power_factor?: number
  ambient_temp_c?: number | number[]
  price_eur_per_mwh?: number | number[]
  dt_hours?: number
  bess?: BessSpecInput | null
  economics: SubstationEconomicsInput
  sharing_mode?: LoadSharingMode
  compliance_mode?: SubstationComplianceMode | null
  bess_unity_pf?: boolean
  include_timeseries?: boolean
}

export interface YearlyProjectionEntry {
  year: number
  load_growth_factor: number
  peak_load_mva_baseline: number
  peak_load_mva_with_bess: number | null
  baseline_compliant: boolean
  bess_compliant: boolean
  baseline_n0_peak_hot_spot_c: number
  baseline_compliance_peak_hot_spot_c: number
  with_bess_n0_peak_hot_spot_c: number | null
  with_bess_compliance_peak_hot_spot_c: number | null
  applied_mva_ceiling: number | null
  annualized_arbitrage_savings_eur: number
  annualized_lol_extension_value_eur: number
}

export interface SubstationDeferralResponse {
  configuration: {
    transformer_count: number
    sharing_mode: LoadSharingMode
    compliance_mode: SubstationComplianceMode
    steps: number
    dt_hours: number
    load_growth_cagr: number
    planning_horizon_years: number
    discount_rate: number
    bess_lifetime_years: number
  }
  load_sharing: Record<string, unknown>
  contingency_year_0: Record<string, unknown>
  deferral: {
    baseline_upgrade_year: number | null
    bess_upgrade_year: number | null
    exact_baseline_breach_year: number | null
    years_deferred: number
    deferred_beyond_horizon: boolean
  }
  npv_economics: {
    upgrade_capex_eur: number
    formula_deferral_value_eur: number
    pv_upgrade_deferral_eur: number
    pv_arbitrage_savings_eur: number
    pv_lol_extension_eur: number
    total_pv_benefits_eur: number
    bess_capex_eur: number
    annual_bess_opex_eur: number
    pv_bess_opex_eur: number
    total_pv_costs_eur: number
    net_npv_eur: number
    benefit_cost_ratio: number | null
    economically_viable: boolean
  }
  baseline: {
    upgrade_year: number | null
    exact_thermal_breach_year: number | null
    year_0_peak_mw: number
    year_0_peak_mva: number
    year_0_n0_peak_hot_spot_c: number
    year_0_n1_peak_hot_spot_c: number | null
    year_0_total_n0_lol_hours: number
    year_0_energy_cost_eur: number
    total_discounted_cost_eur: number
  }
  with_bess: {
    upgrade_year: number | null
    deferred_beyond_horizon: boolean
    year_0_peak_mw: number
    year_0_peak_mva: number
    year_0_n0_peak_hot_spot_c: number
    year_0_n1_peak_hot_spot_c: number | null
    year_0_total_n0_lol_hours: number
    year_0_energy_and_degradation_cost_eur: number
    total_discounted_cost_eur: number
  }
  delta: {
    years_deferred: number
    year_0_peak_mw_reduction: number
    year_0_peak_mva_reduction: number
    year_0_n0_peak_hot_spot_reduction_c: number
    year_0_n1_peak_hot_spot_reduction_c: number | null
    year_0_n0_lol_hours_saved: number
    year_0_energy_cost_savings_eur: number
    net_discounted_savings_npv_eur: number
  }
  yearly_projection: YearlyProjectionEntry[]
  year_0_bess_timeseries: {
    charge_mw: number[]
    discharge_mw: number[]
    net_grid_mw: number[]
    soc_mwh: number[]
    shadow_price_eur_per_mwh: number[]
  } | null
  hydrated_from_environment: EnvironmentHydrationProvenance | null
}

// ─── 2. IEEE 738 Dynamic Line Rating (DLR) ──────────────────────────────────

export interface DynamicLineRatingRequest {
  environment_id?: number | null
  conductor: ConductorPresetName
  voltage_kv: number
  n_conductors_per_phase?: number
  t_max_c?: number
  elevation_m?: number
  ambient_temp_c: number[]
  wind_speed_m_per_s: number[]
  wind_angle_deg?: number | number[]
  solar_irradiance_w_m2?: number | number[]
  generation_mw: number[]
  timestep_hours?: number
  power_factor?: number
  electricity_price_eur_per_mwh?: number | number[]
  co2_intensity_kg_per_mwh?: number | number[]
  wind_speed_derate_factor?: number
  ambient_temp_margin_c?: number
  solar_margin_factor?: number
  rating_confidence_factor?: number
  i_terminal_limit_a?: number | null
  include_timeseries?: boolean
}

export interface DynamicLineRatingResponse {
  n_steps: number
  timestep_hours: number
  total_hours: number
  i_slr_per_conductor_a: number
  i_slr_circuit_a: number
  p_slr_mw: number
  i_terminal_limit_a: number | null
  total_generation_mwh: number
  slr_exported_mwh: number
  slr_curtailed_mwh: number
  dlr_exported_mwh: number
  dlr_curtailed_mwh: number
  slr_conservation_error_mwh: number
  dlr_conservation_error_mwh: number
  curtailment_avoided_mwh: number
  curtailment_avoided_pct: number
  redispatch_cost_saved_eur: number
  co2_avoided_tco2: number
  dlr_uplift_ratio: {
    min: number
    p10: number
    mean: number
    median: number
    p90: number
    max: number
  }
  steps_dlr_below_slr: number
  hours_dlr_below_slr: number
  fraction_dlr_below_slr: number
  steps_terminal_limited: number
  hours_terminal_limited: number
  steps_solar_exceeds_cooling: number
  slr_congested_steps: number
  dlr_congested_steps: number
  congestion_hours_relieved: number
  safety_warnings: string[]
  timeseries: {
    i_dlr_circuit_a: number[]
    p_dlr_mw: number[]
    exported_slr_mw: number[]
    curtailed_slr_mw: number[]
    exported_dlr_mw: number[]
    curtailed_dlr_mw: number[]
    dlr_below_slr_mask: boolean[]
  } | null
  hydrated_from_environment: EnvironmentHydrationProvenance | null
}

// ─── 3. IEEE 519 Harmonics & APF Compensation ───────────────────────────────

export interface PowerQualityHarmonicsRequest {
  environment_id?: number | null
  p_kw: number[]
  q_kvar: number[]
  v_ll_kv: number
  s_sc_mva: number
  x_over_r?: number
  step_hours?: number
  i_demand_a?: number | null
  feeder_resistance_ohm?: number | null
  harmonic_spectrum_ratios?: Record<number, number>
  transformer_rated_kva?: number | null
  transformer_pec_r?: number
  tan_phi_inductive_limit?: number
  tan_phi_capacitive_limit?: number
  reactive_penalty_eur_per_kvarh?: number
  capacitive_penalty_eur_per_kvarh?: number | null
  energy_price_eur_per_kwh?: number | number[]
  apparent_demand_charge_eur_per_kva?: number
  cap_step_kvar?: number
  cap_num_steps?: number
  statcom_max_kvar?: number
  loss_kw_per_kvar?: number
  apf_max_current_a?: number
  apf_efficiency?: number
  apf_loss_factor?: number
  apf_mode?: ApfControlMode
  apf_cost_gated?: boolean
  include_timeseries?: boolean
}

export interface PowerQualityScenarioSummary {
  energy: {
    active_import_kwh: number
    active_export_kwh: number
    active_net_kwh: number
    reactive_inductive_kvarh: number
    reactive_capacitive_kvarh: number
    reactive_excess_inductive_kvarh: number
    reactive_excess_capacitive_kvarh: number
    reactive_excess_total_kvarh: number
    apparent_kvah: number
    feeder_loss_kwh: number
    comp_loss_kwh: number
    apf_loss_kwh: number
    total_loss_kwh: number
  }
  power_quality: {
    peak_i_fundamental_a: number
    peak_i_rms_a: number
    mean_i_rms_a: number
    peak_thd_i_pct: number
    p95_thd_i_pct: number
    peak_tdd_pct: number
    p95_tdd_pct: number
    peak_thd_v_pct: number
    p95_thd_v_pct: number
    min_displacement_pf: number
    mean_displacement_pf: number
    min_true_pf: number
    mean_true_pf: number
    peak_distortion_kva: number
    peak_s_total_kva: number
    peak_p_kw: number
    peak_abs_q_kvar: number
  }
  compliance: {
    ieee519_p95_compliant: boolean
    ieee519_peak_compliant: boolean
    voltage_p95_compliant: boolean
    current_p95_compliant: boolean
    any_ieee519_violation_steps: number
  }
  transformer: {
    rated_kva: number | null
    peak_k_factor: number
    p95_k_factor: number
    min_derated_kva: number | null
    peak_loading_derated_pu: number | null
    overload_steps: number
  }
  costs: {
    reactive_penalty_eur: number
    feeder_loss_cost_eur: number
    comp_loss_cost_eur: number
    apf_loss_cost_eur: number
    apparent_demand_charge_eur: number
    total_cost_eur: number
  }
}

export interface PowerQualityHarmonicsResponse {
  network: {
    n_steps: number
    step_hours: number
    v_ll_kv: number
    s_sc_mva: number
    i_sc_a: number
    i_demand_a: number
    isc_over_il: number | null
    harmonic_orders: number[]
  }
  limits: {
    voltage: { thd_v_limit_pct: number; ihd_v_limit_pct: number }
    current: { tdd_limit_pct: number }
    ihd_i_limits_pct: Record<string, number>
  }
  baseline: PowerQualityScenarioSummary
  compensated: PowerQualityScenarioSummary
  mitigation: {
    cap_step_kvar: number
    cap_num_steps: number
    statcom_max_kvar: number
    apf_max_current_a: number
    apf_active: boolean
    reactive_active: boolean
    cap_avg_steps_engaged: number
    cap_max_steps_engaged: number
    statcom_peak_abs_kvar: number
    apf_peak_current_a: number
  }
  delta: {
    total_cost_savings_eur: number
    reactive_penalty_savings_eur: number
    feeder_loss_savings_kwh: number
    feeder_loss_cost_savings_eur: number
    demand_charge_savings_eur: number
    peak_tdd_reduction_pct: number
    p95_tdd_reduction_pct: number
    peak_thd_v_reduction_pct: number
    p95_thd_v_reduction_pct: number
    peak_k_factor_reduction: number
    peak_s_total_reduction_kva: number
    transformer_overload_steps_avoided: number
    ieee519_violation_steps_avoided: number
  }
  reconciliation: Record<string, number>
  timeseries: {
    baseline: {
      tdd_pct: number[]
      thd_v_pct: number[]
      s_total_kva: number[]
      k_factor: number[]
      q_kvar: number[]
    }
    compensated: {
      tdd_pct: number[]
      thd_v_pct: number[]
      s_total_kva: number[]
      k_factor: number[]
      q_kvar: number[]
    }
    mitigation: {
      cap_steps: number[]
      cap_kvar: number[]
      statcom_kvar: number[]
      apf_current_a: number[]
    }
  } | null
  hydrated_from_environment: EnvironmentHydrationProvenance | null
}

// ─── API Client Functions ───────────────────────────────────────────────────

export function runSubstationDeferral(
  token: string,
  payload: SubstationDeferralRequest,
): Promise<SubstationDeferralResponse> {
  return apiFetch<SubstationDeferralResponse>('/dso-deferral/substation-deferral', {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
  })
}

export function runDynamicLineRating(
  token: string,
  payload: DynamicLineRatingRequest,
): Promise<DynamicLineRatingResponse> {
  return apiFetch<DynamicLineRatingResponse>('/dso-deferral/dynamic-line-rating', {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
  })
}

export function runPowerQualityHarmonics(
  token: string,
  payload: PowerQualityHarmonicsRequest,
): Promise<PowerQualityHarmonicsResponse> {
  return apiFetch<PowerQualityHarmonicsResponse>('/dso-deferral/power-quality-harmonics', {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
  })
}
