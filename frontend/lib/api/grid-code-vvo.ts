import { apiFetch } from '@/lib/api/core'

export interface EnvironmentHydrationMetadata {
  environment_id: number
  environment_name: string
  country: string
  lec_transformer_capacity_kw: number | null
  total_solar_pv_kw: number
  total_battery_power_kw: number
  total_battery_storage_kwh: number
  applied_fields: string[]
}

// ─── 1. Three-Phase Unbalanced LV Power Flow & Active Balancing ─────────────

export interface ThreePhaseBusInput {
  bus_id: number
  p_a_kw?: number
  p_b_kw?: number
  p_c_kw?: number
  q_a_kvar?: number
  q_b_kvar?: number
  q_c_kvar?: number
}

export interface ThreePhaseBranchInput {
  branch_id?: string
  from_bus: number
  to_bus: number
  r1_ohm_per_km: number
  x1_ohm_per_km: number
  r0_ohm_per_km: number
  x0_ohm_per_km: number
  length_km: number
  phase_ampacity_a?: number
  neutral_ampacity_a?: number
}

export interface ThreePhaseInverterInput {
  inverter_id: string
  bus_id: number
  s_max_phase_kva?: number | null
  s_max_total_kva?: number | null
  mode?: 'phase_shifter' | 'bess' | 'pv_bess'
  balance_reactive?: boolean
  p_net_target_kw?: number | number[]
  energy_capacity_kwh?: number | null
  soc_init_kwh?: number | null
  soc_min_kwh?: number | null
  soc_max_kwh?: number | null
}

export interface ThreePhaseUnbalancedRequest {
  environment_id?: number
  base_kv_ll?: number
  slack_bus_id?: number
  slack_voltage_pu?: number
  v_min_pu?: number
  v_max_pu?: number
  vuf_limit_pct?: number
  default_phase_ampacity_a?: number
  default_neutral_ampacity_a?: number
  buses: ThreePhaseBusInput[]
  branches: ThreePhaseBranchInput[]
  inverters?: ThreePhaseInverterInput[]
  dt_hours?: number
  include_step_details?: boolean
}

export interface ThreePhaseBusResult {
  bus_id: number
  vuf_pct: number
  vuf0_pct: number
  voltage_compliant: boolean
  vuf_compliant: boolean
  en_50160_compliant: boolean
  v_a_pu: number
  v_b_pu: number
  v_c_pu: number
  v_a_mag_v: number
  v_b_mag_v: number
  v_c_mag_v: number
}

export interface ThreePhaseBranchResult {
  branch_id: string
  from_bus: number
  to_bus: number
  i_a_mag_a: number
  i_b_mag_a: number
  i_c_mag_a: number
  i_n_mag_a: number
  p_loss_kw: number
  q_loss_kvar: number
  max_phase_current_a: number
  phase_loading_pct: number | null
  neutral_loading_pct: number | null
  phase_overloaded: boolean
  neutral_overloaded: boolean
}

export interface ThreePhasePfSnapshot {
  converged: boolean
  iterations: number
  max_mismatch_pu: number
  base_kv_ll: number
  v_nom_ln_v: number
  slack_bus_id: number
  slack_voltage_pu: number
  summary: {
    en_50160_compliant: boolean
    max_vuf_pct?: number
    max_neutral_current_a?: number
    total_loss_p_kw?: number
    min_voltage_pu?: number
    max_voltage_pu?: number
    voltage_violation_bus_ids?: number[]
    vuf_violation_bus_ids?: number[]
  }
  buses: Record<string, ThreePhaseBusResult>
  branches: ThreePhaseBranchResult[]
}

export interface ThreePhaseComparison {
  baseline_en_50160_compliant: boolean
  balanced_en_50160_compliant: boolean
  en_50160_compliance_rescued: boolean
  baseline_max_vuf_pct?: number
  balanced_max_vuf_pct?: number
  max_vuf_reduction_pct?: number
  max_vuf_relative_reduction_pct?: number
  baseline_max_neutral_current_a?: number
  balanced_max_neutral_current_a?: number
  max_neutral_current_reduction_a?: number
  baseline_loss_p_kw?: number
  balanced_loss_p_kw?: number
  feeder_loss_reduction_kw?: number
  feeder_loss_relative_reduction_pct?: number
}

export interface ThreePhaseUnbalancedResponse {
  mode: 'snapshot' | 'timeseries'
  baseline: ThreePhasePfSnapshot | null
  balanced: ThreePhasePfSnapshot | null
  power_flow: ThreePhasePfSnapshot | null
  dispatches: Array<Record<string, unknown>> | null
  comparison: ThreePhaseComparison | null
  optimizer_iterations: number | null
  hydrated_from_environment: EnvironmentHydrationMetadata | null
}

// ─── 2. Multi-Period OLTC + IEEE 1547 Volt-Var Optimization ─────────────────

export interface ZipCoefficientsInput {
  z: number
  i: number
  p: number
}

export interface OltcBusInput {
  id: string
  is_slack?: boolean
  v0_pu?: number
  zip_p?: ZipCoefficientsInput
  zip_q?: ZipCoefficientsInput
}

export interface OltcBranchInput {
  id: string
  from_bus: string
  to_bus: string
  r_ohm: number
  x_ohm: number
  s_max_kva?: number
}

export interface OltcBusLoadInput {
  p0_kw: number
  q0_kvar: number
}

export interface OltcInverterInput {
  s_rated_kva?: number | null
  p_avail_kw?: number
  volt_var_enabled?: boolean
  volt_watt_enabled?: boolean
  q_max_pu?: number
}

export interface OltcTimestepInput {
  loads: Record<string, OltcBusLoadInput>
  inverters?: Record<string, OltcInverterInput>
  v_primary_pu?: number
  energy_price_eur_per_kwh?: number
}

export interface OltcVvoRequest {
  environment_id?: number
  network: {
    base_kva?: number | null
    base_kv?: number
    default_zip_p?: ZipCoefficientsInput
    default_zip_q?: ZipCoefficientsInput
    buses: OltcBusInput[]
    branches: OltcBranchInput[]
  }
  timesteps: OltcTimestepInput[]
  inverters?: Record<string, OltcInverterInput>
  oltc?: {
    tap_min?: number
    tap_max?: number
    tap_init?: number
    tap_step_pu?: number
    wear_cost_eur_per_step?: number
    max_tap_ops?: number | null
  }
  economics?: {
    dt_hours?: number
    energy_price_eur_per_kwh?: number
    voltage_penalty_eur_per_pu_h?: number
  }
  limits?: {
    v_min_pu?: number
    v_max_pu?: number
    en50160_v_min_pu?: number
    en50160_v_max_pu?: number
  }
}

export interface OltcTrajectorySummary {
  total_cost_eur: number
  tap_wear_cost_eur: number
  loss_cost_eur: number
  cvr_energy_cost_eur: number
  curtailment_cost_eur: number
  voltage_violation_cost_eur: number
  total_loss_kwh: number
  total_load_kwh: number
  total_der_kwh: number
  total_curtailed_kwh: number
  total_voltage_violation_pu_h: number
  en50160_violation_steps: number
  min_voltage_pu: number
  max_voltage_pu: number
  all_converged: boolean
}

export interface OltcTimeseriesStep {
  step: number
  tap_position: number
  tap_change: number
  v_slack_pu: number
  min_voltage_pu: number
  max_voltage_pu: number
  weighted_avg_voltage_pu: number
  total_load_kw: number
  total_der_kw: number
  total_der_kvar: number
  total_curtailed_kw: number
  total_loss_kw: number
}

export interface OltcVvoResponse {
  horizon_steps: number
  dt_hours: number
  tap_grid: number[]
  tap_positions: number[]
  tap_changes: number[]
  total_tap_operations: number
  max_daily_tap_operations: number
  optimized: OltcTrajectorySummary
  baseline: OltcTrajectorySummary
  passive_baseline: OltcTrajectorySummary
  comparison: {
    cost_savings_eur: number
    cost_savings_pct: number
    loss_reduction_kwh: number
    voltage_violation_reduction_pu_h: number
    cvr_savings_vs_baseline_kwh: number
    passive_cost_savings_eur: number
    passive_voltage_violation_reduction_pu_h: number
    passive_en50160_violation_steps_reduced: number
  }
  timeseries: OltcTimeseriesStep[]
  hydrated_from_environment: EnvironmentHydrationMetadata | null
}

// ─── 3. EN 50549-1 / EU 2016/631 / EN 50160 / IEC 60076-7 Compliance ────────

export interface GridCodeComplianceRequest {
  environment_id?: number
  p_der_avail_kw: number[]
  p_load_kw?: number[]
  q_load_kvar?: number[]
  frequency_hz?: number | number[]
  dt_hours?: number
  inverter: {
    s_rated_kva?: number | null
    pf_min?: number
    priority?: 'var' | 'watt'
    volt_var_enabled?: boolean
    volt_watt_enabled?: boolean
  }
  droop?: {
    f_nom_hz?: number
    f_over_hz?: number
    f_under_hz?: number
    s_pct?: number
  }
  feeder: {
    r_ohm: number
    x_ohm: number
    u_nominal_v?: number
    u_source_pu?: number
    i_max_a?: number
    export_limit_kw?: number | null
  }
  transformer: {
    s_rated_kva?: number | null
    ambient_temp_c: number
    thermally_upgraded?: boolean
  }
}

export interface GridCodeFeederReport {
  voltages_pu: number[]
  currents_a: number[]
  min_voltage_pu: number
  max_voltage_pu: number
  max_current_a: number
  within_normal_band_pct: number
  hard_violation_count: number
  overvoltage_count: number
  thermal_violation_count: number
  en50160_compliant: boolean
  export_limit_violation_count: number
  max_export_excess_kw: number
  export_limit_compliant: boolean
  hosting_capacity_kw: number | null
  hosting_capacity_binding: string
}

export interface GridCodeTransformerReport {
  peak_top_oil_temp_c: number
  peak_hot_spot_temp_c: number
  top_oil_limit_c: number
  hot_spot_limit_c: number
  loss_of_life_hours: number
  equivalent_aging_factor: number
  overload_detected: boolean
  hot_spot_temp_c?: number[]
}

export interface GridCodeComplianceResponse {
  verdict: 'PASS' | 'WARN' | 'FAIL'
  reasons: string[]
  total_curtailed_energy_kwh: number
  droop_curtailed_energy_kwh: number
  volt_watt_curtailed_energy_kwh: number
  en50160_compliance_pct: number
  uncontrolled_peak_voltage_pu: number
  controlled_peak_voltage_pu: number
  peak_voltage_reduction_pu: number
  peak_hot_spot_temp_c: number
  export_limit_violations: number
  inverter_p_kw: number[]
  inverter_q_kvar: number[]
  curtailed_kw: number[]
  droop_modes: string[]
  uncontrolled_feeder: GridCodeFeederReport
  controlled_feeder: GridCodeFeederReport
  transformer: GridCodeTransformerReport
  hydrated_from_environment: EnvironmentHydrationMetadata | null
}

// ─── API Client Functions ───────────────────────────────────────────────────

export function runThreePhaseUnbalanced(
  token: string,
  payload: ThreePhaseUnbalancedRequest,
): Promise<ThreePhaseUnbalancedResponse> {
  return apiFetch<ThreePhaseUnbalancedResponse>('/grid-code-vvo/three-phase-unbalanced', {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
  })
}

export function runOltcVvo(
  token: string,
  payload: OltcVvoRequest,
): Promise<OltcVvoResponse> {
  return apiFetch<OltcVvoResponse>('/grid-code-vvo/oltc-vvo', {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
  })
}

export function runGridCodeCompliance(
  token: string,
  payload: GridCodeComplianceRequest,
): Promise<GridCodeComplianceResponse> {
  return apiFetch<GridCodeComplianceResponse>('/grid-code-vvo/grid-code-compliance', {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
  })
}

// ─── Labelled Sample Scenario Builders ──────────────────────────────────────

export function buildSampleThreePhaseRequest(options: {
  environmentId?: number
  slackVoltagePu?: number
  phaseASkewKw?: number
  inverterPhaseKva?: number
} = {}): ThreePhaseUnbalancedRequest {
  const skew = options.phaseASkewKw ?? 16.0
  return {
    ...(options.environmentId ? { environment_id: options.environmentId } : {}),
    base_kv_ll: 0.4,
    slack_bus_id: 0,
    slack_voltage_pu: options.slackVoltagePu ?? 1.0,
    v_min_pu: 0.9,
    v_max_pu: 1.1,
    vuf_limit_pct: 2.0,
    default_phase_ampacity_a: 180.0,
    default_neutral_ampacity_a: 120.0,
    buses: [
      { bus_id: 0 },
      { bus_id: 1, p_a_kw: 8.5, p_b_kw: 3.0, p_c_kw: 2.5, q_a_kvar: 2.0, q_b_kvar: 0.8, q_c_kvar: 0.6 },
      { bus_id: 2, p_a_kw: skew, p_b_kw: 2.5, p_c_kw: 2.0, q_a_kvar: 3.5, q_b_kvar: 0.6, q_c_kvar: 0.5 },
      { bus_id: 3, p_a_kw: Math.max(4.0, skew - 1.0), p_b_kw: -3.5, p_c_kw: 1.5, q_a_kvar: 3.0, q_b_kvar: 0.2, q_c_kvar: 0.4 },
    ],
    branches: [
      {
        branch_id: 'L0-1',
        from_bus: 0,
        to_bus: 1,
        r1_ohm_per_km: 0.206,
        x1_ohm_per_km: 0.08,
        r0_ohm_per_km: 0.824,
        x0_ohm_per_km: 0.32,
        length_km: 0.18,
      },
      {
        branch_id: 'L1-2',
        from_bus: 1,
        to_bus: 2,
        r1_ohm_per_km: 0.206,
        x1_ohm_per_km: 0.08,
        r0_ohm_per_km: 0.824,
        x0_ohm_per_km: 0.32,
        length_km: 0.2,
      },
      {
        branch_id: 'L2-3',
        from_bus: 2,
        to_bus: 3,
        r1_ohm_per_km: 0.32,
        x1_ohm_per_km: 0.082,
        r0_ohm_per_km: 1.28,
        x0_ohm_per_km: 0.328,
        length_km: 0.16,
      },
    ],
    inverters: [
      {
        inverter_id: 'bess-balancer-3',
        bus_id: 3,
        s_max_phase_kva: options.inverterPhaseKva ?? 12.0,
        mode: 'phase_shifter',
        balance_reactive: true,
      },
    ],
  }
}

export function buildSampleOltcVvoRequest(options: {
  environmentId?: number
  wearCostEur?: number
  maxTapOps?: number
  energyPriceEur?: number
} = {}): OltcVvoRequest {
  const pvShape = [
    0.0, 0.0, 0.0, 0.0, 0.0, 0.05, 0.18, 0.38, 0.62, 0.82, 0.95, 1.0,
    0.98, 0.9, 0.74, 0.52, 0.28, 0.1, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0,
  ]
  const loadShape = [
    0.42, 0.38, 0.35, 0.35, 0.38, 0.48, 0.62, 0.78, 0.74, 0.66, 0.6, 0.58,
    0.56, 0.58, 0.62, 0.7, 0.88, 1.05, 1.18, 1.15, 1.02, 0.86, 0.68, 0.52,
  ]

  return {
    ...(options.environmentId ? { environment_id: options.environmentId } : {}),
    network: {
      base_kva: options.environmentId ? null : 400.0,
      base_kv: 0.4,
      default_zip_p: { z: 0.4, i: 0.3, p: 0.3 },
      default_zip_q: { z: 0.5, i: 0.3, p: 0.2 },
      buses: [
        { id: 'B0', is_slack: true },
        { id: 'B1' },
        { id: 'B2' },
        { id: 'B3' },
      ],
      branches: [
        { id: 'L01', from_bus: 'B0', to_bus: 'B1', r_ohm: 0.045, x_ohm: 0.018, s_max_kva: 160.0 },
        { id: 'L12', from_bus: 'B1', to_bus: 'B2', r_ohm: 0.055, x_ohm: 0.02, s_max_kva: 140.0 },
        { id: 'L23', from_bus: 'B2', to_bus: 'B3', r_ohm: 0.06, x_ohm: 0.022, s_max_kva: 120.0 },
      ],
    },
    inverters: {
      B3: {
        s_rated_kva: 60.0,
        p_avail_kw: 0.0,
        volt_var_enabled: true,
        volt_watt_enabled: true,
        q_max_pu: 0.44,
      },
    },
    timesteps: pvShape.map((pv, t) => ({
      loads: {
        B1: { p0_kw: Number((18.0 * loadShape[t]).toFixed(2)), q0_kvar: Number((5.5 * loadShape[t]).toFixed(2)) },
        B2: { p0_kw: Number((24.0 * loadShape[t]).toFixed(2)), q0_kvar: Number((7.2 * loadShape[t]).toFixed(2)) },
        B3: { p0_kw: Number((28.0 * loadShape[t]).toFixed(2)), q0_kvar: Number((8.5 * loadShape[t]).toFixed(2)) },
      },
      inverters: {
        B3: { p_avail_kw: Number((55.0 * pv).toFixed(2)) },
      },
    })),
    oltc: {
      tap_min: -6,
      tap_max: 6,
      tap_init: 0,
      tap_step_pu: 0.0125,
      wear_cost_eur_per_step: options.wearCostEur ?? 0.4,
      max_tap_ops: options.maxTapOps ?? 16,
    },
    economics: {
      dt_hours: 1.0,
      energy_price_eur_per_kwh: options.energyPriceEur ?? 0.18,
      voltage_penalty_eur_per_pu_h: 4000.0,
    },
    limits: {
      v_min_pu: 0.95,
      v_max_pu: 1.05,
      en50160_v_min_pu: 0.9,
      en50160_v_max_pu: 1.1,
    },
  }
}

export function buildSampleGridCodeRequest(options: {
  environmentId?: number
  priority?: 'var' | 'watt'
  feederROhm?: number
  ambientTempC?: number
  zeroExport?: boolean
} = {}): GridCodeComplianceRequest {
  const pDer = [0, 0, 5, 22, 48, 74, 92, 98, 96, 88, 72, 50, 28, 10, 0, 0]
  const pLoad = [18, 16, 15, 16, 14, 12, 10, 9, 10, 12, 16, 22, 28, 32, 26, 20]
  const qLoad = pLoad.map((p) => Number((0.25 * p).toFixed(2)))
  const frequencyHz = pDer.map((_, idx) => (idx === 7 ? 50.35 : idx === 8 ? 50.45 : 50.0))

  return {
    ...(options.environmentId ? { environment_id: options.environmentId } : {}),
    p_der_avail_kw: pDer,
    p_load_kw: pLoad,
    q_load_kvar: qLoad,
    frequency_hz: frequencyHz,
    dt_hours: 0.25,
    inverter: {
      s_rated_kva: 100.0,
      pf_min: 0.9,
      priority: options.priority ?? 'var',
      volt_var_enabled: true,
      volt_watt_enabled: true,
    },
    droop: {
      f_nom_hz: 50.0,
      f_over_hz: 50.2,
      f_under_hz: 49.8,
      s_pct: 5.0,
    },
    feeder: {
      r_ohm: options.feederROhm ?? 0.22,
      x_ohm: 0.08,
      u_nominal_v: 400.0,
      u_source_pu: 1.02,
      i_max_a: 220.0,
      ...(options.zeroExport ? { export_limit_kw: 0.0 } : {}),
    },
    transformer: {
      s_rated_kva: 160.0,
      ambient_temp_c: options.ambientTempC ?? 25.0,
    },
  }
}
