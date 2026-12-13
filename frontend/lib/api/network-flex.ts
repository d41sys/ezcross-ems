import { apiFetch } from '@/lib/api/core'

export type NetworkFlexDataSource =
  | 'database_environment_with_user_feeder'
  | 'user_supplied'
  | 'sample_preset'

export interface RadialBusInput {
  bus_id: string
  is_slack?: boolean
}

export interface RadialBranchInput {
  branch_id: string
  from_bus: string
  to_bus: string
  r_ohm: number
  x_ohm: number
  s_max_kva: number
}

export interface RadialFeederInput {
  v_nom_kv: number
  v_slack_pu?: number
  v_min_pu?: number
  v_max_pu?: number
  pcc_s_max_kva?: number | null
  buses: RadialBusInput[]
  branches: RadialBranchInput[]
}

export interface BuildingBessInput {
  capacity_kwh?: number
  max_charge_kw?: number
  max_discharge_kw?: number
  soc_min?: number
  soc_max?: number
  soc_init?: number
  soc_terminal?: number | null
  enforce_terminal_soc?: boolean
  eta_charge?: number
  eta_discharge?: number
  degradation_eur_per_kwh?: number
}

export interface BuildingAdmmInput {
  building_id: string
  bus_id: string
  demand_kw: number[]
  pv_kw?: number[] | null
  q_base_kvar?: number[] | null
  bess?: BuildingBessInput | null
  inverter_s_max_kva?: number | null
  q_min_kvar?: number | null
  q_max_kvar?: number | null
  allow_pv_curtailment?: boolean
  pv_curtailment_cost_eur_per_kwh?: number
}

export interface NetworkAdmmOpfRequest {
  environment_id?: number | null
  preset_source?: 'user_supplied' | 'sample_preset' | null
  feeder: RadialFeederInput
  buildings: BuildingAdmmInput[]
  import_price_eur_per_kwh: number | number[]
  export_price_eur_per_kwh?: number | number[] | null
  dt_hours?: number
  max_iter?: number
  abs_tol?: number
  rel_tol?: number
  over_relaxation_alpha?: number
  initial_rho?: number | null
}

export interface BuildingExchangeRead {
  bus_id: string
  p_net_kw: number[]
  q_net_kvar: number[]
}

export interface NetworkAwareDispatchResult {
  total_cost_eur: number
  bus_voltages_pu: Record<string, number[]>
  v_min_pu: number
  v_max_pu: number
  voltage_violations: number
  max_voltage_excursion_pu: number
  branch_loading_pct: Record<string, number[]>
  branch_peak_loading_pct: Record<string, number>
  max_branch_loading_pct: number
  thermal_violations: number
  pcc_p_kw: number[]
  pcc_q_kvar: number[]
  pcc_loading_pct: number[]
  max_pcc_loading_pct: number
  pcc_violations: number
  bus_congestion_shadow_price_eur_per_kwh: Record<string, number[]>
  branch_congestion_shadow_price_eur_per_kvah: Record<string, number[]>
  max_congestion_shadow_price_eur_per_kwh: number
  all_inverters_feasible: boolean
  building_exchanges: Record<string, BuildingExchangeRead>
}

export interface CopperPlateBaselineResult {
  total_cost_eur: number
  bus_voltages_pu: Record<string, number[]>
  v_min_pu: number
  v_max_pu: number
  voltage_violations: number
  max_voltage_excursion_pu: number
  branch_loading_pct: Record<string, number[]>
  branch_peak_loading_pct: Record<string, number>
  max_branch_loading_pct: number
  thermal_violations: number
  pcc_p_kw: number[]
  pcc_q_kvar: number[]
  pcc_loading_pct: number[]
  max_pcc_loading_pct: number
  pcc_violations: number
}

export interface CentralizedOpfReferenceResult {
  total_cost_eur: number
  admm_vs_centralized_rel_gap: number
  v_min_pu: number
  v_max_pu: number
  voltage_violations: number
  thermal_violations: number
}

export interface AdmmBaselineDelta {
  voltage_violations_eliminated: number
  thermal_violations_eliminated: number
  max_voltage_excursion_reduction_pu: number
  network_feasibility_cost_delta_eur: number
}

export interface PrivacyAuditResult {
  shared_fields: string[]
  private_fields_retained_locally: string[]
  coordinator_accesses_private_profiles: boolean
}

export interface NetworkAdmmOpfResponse {
  data_source: NetworkFlexDataSource
  environment_id: number | null
  hydrated_pcc_s_max_kva: number
  hydration_notes: string[]
  converged: boolean
  iterations: number
  final_rho: number
  primal_residual_history: number[]
  dual_residual_history: number[]
  rho_history: number[]
  network_aware: NetworkAwareDispatchResult
  copper_plate_baseline: CopperPlateBaselineResult
  centralized_reference: CentralizedOpfReferenceResult
  baseline_delta: AdmmBaselineDelta
  privacy_audit: PrivacyAuditResult
}

export interface DerCapabilityInput {
  der_id: string
  bus_id: string
  p_min_kw: number
  p_max_kw: number
  q_min_kvar?: number | null
  q_max_kvar?: number | null
  s_rated_kva: number
  p_base_kw?: number
  q_base_kvar?: number
}

export interface PqFeasibleOperatingRegionRequest {
  environment_id?: number | null
  preset_source?: 'user_supplied' | 'sample_preset' | null
  feeder: RadialFeederInput
  ders: DerCapabilityInput[]
  n_directions?: number
}

export interface PqVertexRead {
  p_kw: number
  q_kvar: number
}

export interface BindingBusRead {
  bus_id: string
  binding_directions: number
  min_voltage_pu: number
  max_voltage_pu: number
  bound_hit: 'upper' | 'lower' | 'both'
}

export interface BindingBranchRead {
  branch_id: string
  binding_directions: number
  max_loading_pct: number
}

export interface PqRegionPolygonResult {
  vertices: PqVertexRead[]
  vertex_count: number
  area_kva2: number
  p_min_kw: number
  p_max_kw: number
  q_min_kvar: number
  q_max_kvar: number
  all_vertices_feasible: boolean
  binding_buses: BindingBusRead[]
  binding_branches: BindingBranchRead[]
}

export interface PqForBaselineDelta {
  copper_plate_area_kva2: number
  network_aware_area_kva2: number
  for_area_shrink_pct: number
  active_import_headroom_delta_kw: number
  active_export_headroom_delta_kw: number
  reactive_inductive_delta_kvar: number
  reactive_capacitive_delta_kvar: number
  binding_buses: BindingBusRead[]
  binding_branches: BindingBranchRead[]
}

export interface PqFeasibleOperatingRegionResponse {
  data_source: NetworkFlexDataSource
  environment_id: number | null
  hydrated_pcc_s_max_kva: number
  hydration_notes: string[]
  n_directions: number
  copper_plate_for: PqRegionPolygonResult
  network_aware_for: PqRegionPolygonResult
  baseline_delta: PqForBaselineDelta
}

export function solveNetworkAwareAdmm(
  token: string,
  payload: NetworkAdmmOpfRequest,
): Promise<NetworkAdmmOpfResponse> {
  return apiFetch<NetworkAdmmOpfResponse>('/network-flex/admm-opf', {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
  })
}

export function computePqFeasibleOperatingRegion(
  token: string,
  payload: PqFeasibleOperatingRegionRequest,
): Promise<PqFeasibleOperatingRegionResponse> {
  return apiFetch<PqFeasibleOperatingRegionResponse>('/network-flex/pq-for', {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
  })
}

// ─── Labelled Sample Presets (4-bus Dutch 400 V radial LV LEC feeder) ───────

function round3(value: number): number {
  return Math.round(value * 1000) / 1000
}

function buildSampleDutchLvFeeder(
  pccSmaxKva: number,
  branchSmax: [number, number, number],
): RadialFeederInput {
  return {
    v_nom_kv: 0.4,
    v_slack_pu: 1.0,
    v_min_pu: 0.9,
    v_max_pu: 1.1,
    pcc_s_max_kva: pccSmaxKva,
    buses: [
      { bus_id: 'B0_PCC', is_slack: true },
      { bus_id: 'B1_NORTH', is_slack: false },
      { bus_id: 'B2_MID', is_slack: false },
      { bus_id: 'B3_END', is_slack: false },
    ],
    branches: [
      {
        branch_id: 'L1_PCC_B1',
        from_bus: 'B0_PCC',
        to_bus: 'B1_NORTH',
        r_ohm: 0.14,
        x_ohm: 0.06,
        s_max_kva: branchSmax[0],
      },
      {
        branch_id: 'L2_B1_B2',
        from_bus: 'B1_NORTH',
        to_bus: 'B2_MID',
        r_ohm: 0.18,
        x_ohm: 0.08,
        s_max_kva: branchSmax[1],
      },
      {
        branch_id: 'L3_B2_B3',
        from_bus: 'B2_MID',
        to_bus: 'B3_END',
        r_ohm: 0.24,
        x_ohm: 0.1,
        s_max_kva: branchSmax[2],
      },
    ],
  }
}

export function createSampleDutchLvPqForRequest(options?: {
  environmentId?: number | null
  pccSmaxKva?: number | null
  nDirections?: number
}): PqFeasibleOperatingRegionRequest {
  const feeder = buildSampleDutchLvFeeder(75, [52, 36, 24])
  if (options?.pccSmaxKva !== undefined) {
    feeder.pcc_s_max_kva = options.pccSmaxKva
  }
  return {
    environment_id: options?.environmentId ?? null,
    preset_source: options?.environmentId ? null : 'sample_preset',
    feeder,
    ders: [
      {
        der_id: 'DER_B1_PV_BESS',
        bus_id: 'B1_NORTH',
        p_min_kw: -18,
        p_max_kw: 12,
        s_rated_kva: 22,
        p_base_kw: 5,
        q_base_kvar: 1,
      },
      {
        der_id: 'DER_B2_PV_BESS',
        bus_id: 'B2_MID',
        p_min_kw: -22,
        p_max_kw: 14,
        s_rated_kva: 26,
        p_base_kw: 4,
        q_base_kvar: 0.8,
      },
      {
        der_id: 'DER_B3_PV_BESS',
        bus_id: 'B3_END',
        p_min_kw: -24,
        p_max_kw: 16,
        s_rated_kva: 28,
        p_base_kw: 3,
        q_base_kvar: 0.5,
      },
    ],
    n_directions: options?.nDirections ?? 36,
  }
}

export function createSampleDutchLvAdmmRequest(options?: {
  environmentId?: number | null
  pccSmaxKva?: number | null
  maxIter?: number
  overRelaxationAlpha?: number
}): NetworkAdmmOpfRequest {
  const hours = Array.from({ length: 24 }, (_, h) => h)
  const pvShape = hours.map((h) =>
    h >= 6 && h <= 18 ? Math.max(0, Math.sin((Math.PI * (h - 6)) / 12)) : 0,
  )
  const demShape = hours.map(
    (h) =>
      0.45 +
      0.35 * Math.exp(-0.5 * ((h - 19) / 2.5) ** 2) +
      0.2 * Math.exp(-0.5 * ((h - 8) / 2) ** 2),
  )
  const importPrice = hours.map((h) =>
    round3(0.22 + 0.14 * Math.exp(-0.5 * ((h - 19) / 2.5) ** 2) - 0.06 * pvShape[h]),
  )
  const exportPrice = hours.map(() => 0.09)

  const feeder = buildSampleDutchLvFeeder(65, [46, 32, 20])
  if (options?.pccSmaxKva !== undefined) {
    feeder.pcc_s_max_kva = options.pccSmaxKva
  }

  return {
    environment_id: options?.environmentId ?? null,
    preset_source: options?.environmentId ? null : 'sample_preset',
    feeder,
    buildings: [
      {
        building_id: 'lec_b1_north',
        bus_id: 'B1_NORTH',
        demand_kw: demShape.map((d) => round3(12 * d)),
        pv_kw: pvShape.map((p) => round3(18 * p)),
        q_base_kvar: demShape.map((d) => round3(2 * d)),
        bess: {
          capacity_kwh: 25,
          max_charge_kw: 10,
          max_discharge_kw: 10,
          soc_min: 0.1,
          soc_max: 0.9,
          soc_init: 0.5,
          eta_charge: 0.95,
          eta_discharge: 0.95,
          degradation_eur_per_kwh: 0.01,
        },
        inverter_s_max_kva: 24,
        allow_pv_curtailment: true,
        pv_curtailment_cost_eur_per_kwh: 0.02,
      },
      {
        building_id: 'lec_b2_mid',
        bus_id: 'B2_MID',
        demand_kw: demShape.map((d) => round3(10 * d)),
        pv_kw: pvShape.map((p) => round3(24 * p)),
        q_base_kvar: demShape.map((d) => round3(1.5 * d)),
        bess: {
          capacity_kwh: 30,
          max_charge_kw: 12,
          max_discharge_kw: 12,
          soc_min: 0.1,
          soc_max: 0.9,
          soc_init: 0.5,
          eta_charge: 0.95,
          eta_discharge: 0.95,
          degradation_eur_per_kwh: 0.01,
        },
        inverter_s_max_kva: 30,
        allow_pv_curtailment: true,
        pv_curtailment_cost_eur_per_kwh: 0.02,
      },
      {
        building_id: 'lec_b3_end',
        bus_id: 'B3_END',
        demand_kw: demShape.map((d) => round3(8 * d)),
        pv_kw: pvShape.map((p) => round3(32 * p)),
        q_base_kvar: demShape.map((d) => round3(1 * d)),
        bess: {
          capacity_kwh: 35,
          max_charge_kw: 14,
          max_discharge_kw: 14,
          soc_min: 0.1,
          soc_max: 0.9,
          soc_init: 0.5,
          eta_charge: 0.95,
          eta_discharge: 0.95,
          degradation_eur_per_kwh: 0.01,
        },
        inverter_s_max_kva: 36,
        allow_pv_curtailment: true,
        pv_curtailment_cost_eur_per_kwh: 0.02,
      },
    ],
    import_price_eur_per_kwh: importPrice,
    export_price_eur_per_kwh: exportPrice,
    dt_hours: 1,
    max_iter: options?.maxIter ?? 300,
    over_relaxation_alpha: options?.overRelaxationAlpha ?? 1.6,
  }
}
