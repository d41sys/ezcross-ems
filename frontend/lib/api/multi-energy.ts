import { apiFetch } from '@/lib/api/core'

export type DataSourceKind = 'environment_db' | 'user_input' | 'sample_preset'
export type ConstructionClass = 'very_light' | 'light' | 'medium' | 'heavy' | 'very_heavy'
export type ComfortCategory = 'I' | 'II' | 'III' | 'IV'
export type PipeConfiguration = 'single_pair' | 'twin'
export type DhnNodeType = 'source' | 'junction' | 'substation'

// ─── 1. 5R1C Thermal Envelope & EN 16798-1 Flexibility ───────────────────────

export interface ThermalFlexRequest {
  environment_id?: number | null
  building_id?: number | null
  floor_area_m2?: number | null
  construction_class?: ConstructionClass
  h_tr_op_w_per_k?: number | null
  u_opaque_w_per_m2k?: number | null
  a_opaque_m2?: number | null
  h_tr_w_w_per_k?: number | null
  u_window_w_per_m2k?: number | null
  a_window_m2?: number | null
  h_ve_w_per_k?: number | null
  ach?: number | null
  volume_m3?: number | null
  t_m_init_c?: number
  t_out_c?: number[] | null
  t_sup_c?: number[] | number | null
  internal_gains_kw?: number[] | number
  solar_gains_kw?: number[] | number
  dt_hours?: number
  comfort_category?: ComfortCategory | null
  t_min_c?: number | null
  t_max_c?: number | null
  t_heat_set_c?: number | null
  t_cool_set_c?: number | null
  max_heat_kw?: number
  max_cool_kw?: number | null
  flexibility_horizon_steps?: number | null
  include_series?: boolean
  preset_label?: string | null
}

export interface ThermalComfortBand {
  category: ComfortCategory | null
  t_min_c: number
  t_max_c: number
}

export interface ThermalFlexBaselineDelta {
  preheat_shift_kwh_th: number
  shed_shift_kwh_th: number
  preheat_stored_mass_kwh_th: number
  preheat_hours: number
  coasting_hours: number
  comfort_compliance_pct: number
  time_constant_hours: number
  baseline_heating_kwh_th: number
  baseline_cooling_kwh_th: number
  underheat_kh: number
  overheat_kh: number
  theoretical_band_storage_kwh_th: number
  energy_balance_reconciled: boolean
}

export interface ThermalFlexSeries {
  t_out_c: number[]
  t_op_c: number[]
  t_air_c: number[]
  t_m_c: number[]
  hvac_power_kw: number[]
  envelope_loss_kw: number[]
  comfort_min_c: number[]
  comfort_max_c: number[]
}

export interface ThermalFlexResponse {
  data_source: DataSourceKind
  is_sample: boolean
  preset_label: string | null
  environment_id: number | null
  environment_name: string | null
  building_id: number | null
  building_name: string | null
  hydration_notes: string[]
  unit_conversions: Record<string, number>
  comfort_band: ThermalComfortBand
  baseline_delta: ThermalFlexBaselineDelta
  parameters: Record<string, number | string | null>
  summary: Record<string, number | string | boolean>
  thermal_flexibility: Record<string, number | string | boolean>
  series: ThermalFlexSeries | null
}

// ─── 2. Multi-Carrier Sector-Coupling Flexibility ────────────────────────────

export interface SectorBessInput {
  capacity_kwh: number
  max_charge_kw: number
  max_discharge_kw: number
  min_soc?: number
  max_soc?: number
  initial_soc?: number
  charge_efficiency?: number
  discharge_efficiency?: number
  dispatch_kw?: number[] | number
}

export interface SectorHeatPumpInput {
  rated_thermal_kw: number
  source_temp_c?: number[] | number
  sink_temp_c?: number[] | number
  source_out_temp_delta_c?: number
  sink_in_temp_delta_c?: number
  quality_grade?: number
  degradation_coeff?: number
  cop_min?: number
  cop_max?: number
  bivalent_temp_c?: number
  operation_limit_temp_c?: number
  enable_backup_heater?: boolean
  require_tes_backing?: boolean
  thermal_dispatch_kw?: number[] | number | null
}

export interface SectorThermalStorageInput {
  volume_liters?: number | null
  mass_kg?: number | null
  density_kg_per_l?: number
  specific_heat_kj_per_kg_k?: number
  temp_min_c?: number
  temp_max_c?: number
  initial_temp_c?: number
  ambient_temp_c?: number[] | number
  ua_w_per_k?: number
  max_charge_kw: number
  max_discharge_kw: number
  charge_efficiency?: number
  discharge_efficiency?: number
  charge_request_kw?: number[] | null
  discharge_request_kw?: number[] | null
}

export interface SectorChpInput {
  rated_electric_kw: number
  eta_el?: number
  eta_th?: number
  min_load_ratio?: number
  dispatch_electric_kw?: number[] | number
  allow_shutdown?: boolean
}

export interface SectorP2xInput {
  rated_electric_kw: number
  eta_el_to_h2?: number
  min_load_ratio?: number
  standby_kw?: number
  h2_storage_capacity_kg: number
  initial_h2_kg?: number
  min_h2_kg?: number
  electric_input_request_kw?: number[] | number
  h2_demand_kg?: number[] | number
}

export interface SectorEvSessionInput {
  session_id?: string | null
  arrival_step: number
  departure_step: number
  battery_capacity_kwh: number
  initial_soc: number
  target_soc: number
  min_soc?: number
  max_soc?: number
  max_charge_kw: number
  max_discharge_kw?: number
  charge_efficiency?: number
  discharge_efficiency?: number
  ramp_rate_kw_per_step?: number | null
  proposed_profile_kw?: number[] | null
}

export interface SectorEvInput {
  sessions: SectorEvSessionInput[]
  schedule_limit_kw?: number[] | number | null
  v2g_export_limit_kw?: number[] | number | null
}

export interface SectorCouplingRequest {
  environment_id?: number | null
  horizon_steps?: number
  dt_hours?: number
  base_electric_load_kw?: number[] | number
  thermal_demand_kw?: number[] | number
  pv_generation_kw?: number[] | number | null
  bess?: SectorBessInput | null
  heat_pump?: SectorHeatPumpInput | null
  thermal_storage?: SectorThermalStorageInput | null
  chp?: SectorChpInput | null
  p2x?: SectorP2xInput | null
  ev?: SectorEvInput | null
  hydrate_from_environment?: boolean
  preset_label?: string | null
}

export interface SectorCouplingBaselineDelta {
  uncoupled_grid_import_kwh: number
  coupled_grid_import_kwh: number
  grid_import_delta_kwh: number
  uncoupled_self_consumption_pct: number
  coupled_self_consumption_pct: number
  self_consumption_delta_pct: number
  uncoupled_thermal_deficit_kwh: number
  coupled_thermal_deficit_kwh: number
  thermal_served_gain_kwh: number
  peak_flex_up_kw: number
  peak_flex_down_kw: number
  total_flex_up_kwh: number
  total_flex_down_kwh: number
  energy_conserved: boolean
}

export interface SectorCouplingResponse {
  data_source: DataSourceKind
  is_sample: boolean
  preset_label: string | null
  environment_id: number | null
  environment_name: string | null
  hydration_notes: string[]
  horizon_steps: number
  dt_hours: number
  active_subsystems: string[]
  baseline_delta: SectorCouplingBaselineDelta
  summary_kpis: Record<string, number>
  uncoupled_summary_kpis: Record<string, number>
  energy_conservation: Record<string, number | boolean>
  flex_up_kw: number[]
  flex_down_kw: number[]
  flex_by_asset: Record<string, { flex_up_kw: number[]; flex_down_kw: number[] }>
  carriers: Record<string, Record<string, number[]>>
}

// ─── 3. 4GDH / 5GDHC District Heating Network ────────────────────────────────

export interface DhnNodeInput {
  id: string
  type: DhnNodeType
}

export interface DhnSegmentInput {
  id: string
  from_node: string
  to_node: string
  length_m: number
  inner_diameter_m: number
  outer_diameter_m?: number | null
  jacket_diameter_m?: number | null
  insulation_conductivity_w_m_k?: number | null
  soil_conductivity_w_m_k?: number | null
  burial_depth_m?: number | null
  configuration?: PipeConfiguration | null
  pipe_spacing_m?: number | null
  twin_mutual_factor?: number | null
  roughness_m?: number | null
  minor_loss_zeta?: number | null
  max_velocity_m_s?: number | null
  max_dp_pa_per_m?: number | null
  round_trip?: boolean | null
}

export interface DhnSupplyCurveInput {
  t_outdoor_design_c?: number
  t_outdoor_cutoff_c?: number
  t_supply_max_c?: number
  t_supply_min_c?: number
}

export interface DistrictHeatingRequest {
  environment_id?: number | null
  nodes: DhnNodeInput[]
  segments: DhnSegmentInput[]
  substation_demands_kw: Record<string, number[]>
  supply_temp_c?: number[] | number | null
  return_temp_c?: number[] | number | null
  delta_t_c?: number | null
  outdoor_temp_c?: number[] | number | null
  supply_curve?: DhnSupplyCurveInput | null
  ground_temp_c?: number[] | number
  timestep_hours?: number
  pump_efficiency?: number
  max_velocity_m_s?: number
  max_dp_pa_per_m?: number
  configuration?: PipeConfiguration
  max_source_capacity_kw?: number | null
  include_timeseries?: boolean
  compare_3gdh_baseline?: boolean
  baseline_supply_temp_c?: number
  baseline_return_temp_c?: number
  preset_label?: string | null
}

export interface DistrictHeatingBaselineDelta {
  baseline_compared: boolean
  baseline_generation: string
  baseline_supply_temp_c: number
  baseline_return_temp_c: number
  baseline_heat_loss_kwh: number
  candidate_heat_loss_kwh: number
  heat_loss_reduction_kwh: number
  heat_loss_reduction_pct: number
  baseline_thermal_efficiency_pct: number
  candidate_thermal_efficiency_pct: number
  thermal_efficiency_delta_pct: number
  baseline_pump_energy_kwh: number
  candidate_pump_energy_kwh: number
  pump_energy_delta_kwh: number
  network_generation: string
}

export interface DhnSegmentReport {
  id: string
  from_node: string
  to_node: string
  length_m: number
  inner_diameter_m: number
  configuration: string
  total_heat_loss_kwh: number
  pump_energy_kwh: number
  peak_thermal_flow_kw: number
  peak_mass_flow_kg_s: number
  max_velocity_m_s: number
  max_velocity_limit_m_s: number
  max_dp_pa_per_m: number
  max_dp_limit_pa_per_m: number
  max_dp_total_pa: number
  velocity_violation_steps: number
  pressure_gradient_violation_steps: number
  velocity_violation: boolean
  pressure_gradient_violation: boolean
}

export interface DhnBottleneckSegment {
  segment_id: string
  max_velocity_m_s: number
  max_velocity_limit_m_s: number
  velocity_utilization: number
  max_dp_pa_per_m: number
  max_dp_limit_pa_per_m: number
  dp_utilization: number
  severity: number
  velocity_violation_steps: number
  pressure_gradient_violation_steps: number
}

export interface DistrictHeatingResponse {
  data_source: DataSourceKind
  is_sample: boolean
  preset_label: string | null
  environment_id: number | null
  environment_name: string | null
  building_count: number | null
  connected_to_network_count: number | null
  hydration_notes: string[]
  topology: Record<string, number | string>
  summary: Record<string, number | boolean>
  energy_balance: Record<string, number | boolean>
  kpis: {
    network_generation: string
    linear_heat_density_mwh_per_m: number
    specific_heat_loss_pct: number
    thermal_efficiency_pct: number
    pump_to_heat_ratio: number
  }
  segments: DhnSegmentReport[]
  bottleneck_segments: DhnBottleneckSegment[]
  hydraulic_compliant: boolean
  energy_reconciled: boolean
  baseline_delta: DistrictHeatingBaselineDelta
  timeseries: Record<string, number[]> | null
}

// ─── API Client Functions ────────────────────────────────────────────────────

export function evaluateThermalFlex(
  token: string,
  payload: ThermalFlexRequest,
): Promise<ThermalFlexResponse> {
  return apiFetch<ThermalFlexResponse>('/multi-energy/thermal-flex', {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
  })
}

export function evaluateSectorCoupling(
  token: string,
  payload: SectorCouplingRequest,
): Promise<SectorCouplingResponse> {
  return apiFetch<SectorCouplingResponse>('/multi-energy/sector-coupling', {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
  })
}

export function evaluateDistrictHeating(
  token: string,
  payload: DistrictHeatingRequest,
): Promise<DistrictHeatingResponse> {
  return apiFetch<DistrictHeatingResponse>('/multi-energy/district-heating', {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
  })
}

// ─── Explicitly Labelled Sample Presets ──────────────────────────────────────

export interface NamedSamplePreset<T> {
  id: string
  label: string
  description: string
  payload: T
}

export const THERMAL_SAMPLE_PRESETS: NamedSamplePreset<ThermalFlexRequest>[] = [
  {
    id: 'nordic-campus-heavy',
    label: 'Sample: Chalmers-Style Heavy Campus Wing',
    description: 'High thermal-mass masonry campus building on a cold Nordic winter day (-2 to +4 °C).',
    payload: {
      floor_area_m2: 1200,
      construction_class: 'heavy',
      u_opaque_w_per_m2k: 0.28,
      u_window_w_per_m2k: 1.1,
      ach: 0.45,
      t_m_init_c: 21.0,
      t_out_c: [
        -2.0, -2.5, -3.0, -3.0, -2.5, -2.0, -1.0, 0.5, 1.5, 2.5, 3.5, 4.0,
        4.0, 3.5, 2.5, 1.5, 0.5, -0.5, -1.0, -1.5, -2.0, -2.0, -2.5, -2.5,
      ],
      internal_gains_kw: [
        2.0, 2.0, 2.0, 2.0, 2.0, 2.5, 4.0, 8.0, 12.0, 14.0, 14.0, 14.0,
        12.0, 14.0, 14.0, 12.0, 9.0, 6.0, 3.5, 2.5, 2.0, 2.0, 2.0, 2.0,
      ],
      solar_gains_kw: [
        0, 0, 0, 0, 0, 0, 0, 0.5, 2.0, 4.5, 6.5, 7.5,
        7.0, 5.5, 3.5, 1.5, 0.2, 0, 0, 0, 0, 0, 0, 0,
      ],
      dt_hours: 1.0,
      comfort_category: 'II',
      t_heat_set_c: 21.0,
      t_cool_set_c: 25.0,
      max_heat_kw: 75,
      max_cool_kw: 40,
      include_series: true,
      preset_label: 'Sample: Chalmers-Style Heavy Campus Wing',
    },
  },
  {
    id: 'benelux-office-medium',
    label: 'Sample: OpenThor-Style Medium-Mass Office',
    description: 'Medium-mass research office with mild Atlantic winter temperatures (+3 to +10 °C).',
    payload: {
      floor_area_m2: 650,
      construction_class: 'medium',
      u_opaque_w_per_m2k: 0.35,
      u_window_w_per_m2k: 1.35,
      ach: 0.6,
      t_m_init_c: 21.0,
      t_out_c: [
        3.5, 3.0, 3.0, 3.2, 3.5, 4.0, 5.0, 6.0, 7.2, 8.5, 9.2, 10.0,
        10.2, 9.8, 9.0, 8.0, 7.0, 6.0, 5.2, 4.8, 4.4, 4.0, 3.8, 3.6,
      ],
      internal_gains_kw: 4.5,
      solar_gains_kw: [
        0, 0, 0, 0, 0, 0, 0.5, 1.5, 3.5, 5.5, 7.5, 8.5,
        8.0, 6.5, 4.5, 2.5, 1.0, 0, 0, 0, 0, 0, 0, 0,
      ],
      dt_hours: 1.0,
      comfort_category: 'II',
      t_heat_set_c: 20.5,
      t_cool_set_c: 25.5,
      max_heat_kw: 40,
      max_cool_kw: 30,
      include_series: true,
      preset_label: 'Sample: OpenThor-Style Medium-Mass Office',
    },
  },
]

export const SECTOR_SAMPLE_PRESETS: NamedSamplePreset<SectorCouplingRequest>[] = [
  {
    id: 'chalmers-chp-dh',
    label: 'Sample: Chalmers Campus CHP + HP + TES',
    description: 'Coupled campus electricity & district heating with PV, BESS, heat pump, sensible TES, and CHP.',
    payload: {
      horizon_steps: 24,
      dt_hours: 1.0,
      base_electric_load_kw: [
        55, 52, 50, 50, 54, 65, 85, 110, 130, 140, 145, 142,
        138, 140, 135, 128, 120, 112, 98, 86, 76, 68, 62, 58,
      ],
      thermal_demand_kw: [
        115, 118, 120, 122, 125, 135, 150, 160, 155, 140, 125, 115,
        110, 112, 118, 128, 142, 152, 150, 142, 134, 126, 120, 116,
      ],
      pv_generation_kw: [
        0, 0, 0, 0, 0, 0, 6, 22, 48, 76, 98, 112,
        115, 108, 92, 68, 38, 14, 2, 0, 0, 0, 0, 0,
      ],
      bess: {
        capacity_kwh: 300,
        max_charge_kw: 90,
        max_discharge_kw: 90,
        initial_soc: 0.5,
        dispatch_kw: 0,
      },
      heat_pump: {
        rated_thermal_kw: 120,
        source_temp_c: 4.0,
        sink_temp_c: 48.0,
        require_tes_backing: true,
      },
      thermal_storage: {
        volume_liters: 12000,
        temp_min_c: 35,
        temp_max_c: 75,
        initial_temp_c: 58,
        max_charge_kw: 90,
        max_discharge_kw: 90,
      },
      chp: {
        rated_electric_kw: 65,
        eta_el: 0.36,
        eta_th: 0.49,
        min_load_ratio: 0.4,
        dispatch_electric_kw: 45,
      },
      hydrate_from_environment: false,
      preset_label: 'Sample: Chalmers Campus CHP + HP + TES',
    },
  },
  {
    id: 'openthor-p2x-ev',
    label: 'Sample: OpenThor PV + BESS + P2X + EV Hub',
    description: 'High-PV living lab coupling heat pumps, BESS, electrolyser H2 buffer, and V2G fleet chargers.',
    payload: {
      horizon_steps: 24,
      dt_hours: 1.0,
      base_electric_load_kw: 65,
      thermal_demand_kw: 75,
      pv_generation_kw: [
        0, 0, 0, 0, 0, 0, 15, 45, 95, 145, 185, 210,
        215, 200, 170, 125, 70, 25, 5, 0, 0, 0, 0, 0,
      ],
      bess: {
        capacity_kwh: 400,
        max_charge_kw: 120,
        max_discharge_kw: 120,
        initial_soc: 0.45,
        dispatch_kw: 0,
      },
      heat_pump: {
        rated_thermal_kw: 90,
        source_temp_c: 8.0,
        sink_temp_c: 38.0,
        require_tes_backing: false,
      },
      p2x: {
        rated_electric_kw: 80,
        eta_el_to_h2: 0.68,
        h2_storage_capacity_kg: 120,
        initial_h2_kg: 30,
        electric_input_request_kw: [
          0, 0, 0, 0, 0, 0, 0, 0, 25, 50, 70, 75,
          75, 70, 55, 35, 15, 0, 0, 0, 0, 0, 0, 0,
        ],
        h2_demand_kg: 0.4,
      },
      ev: {
        sessions: [
          {
            session_id: 'fleet_1',
            arrival_step: 8,
            departure_step: 17,
            battery_capacity_kwh: 75,
            initial_soc: 0.3,
            target_soc: 0.85,
            max_charge_kw: 22,
            max_discharge_kw: 11,
          },
          {
            session_id: 'fleet_2',
            arrival_step: 9,
            departure_step: 18,
            battery_capacity_kwh: 65,
            initial_soc: 0.35,
            target_soc: 0.8,
            max_charge_kw: 22,
            max_discharge_kw: 11,
          },
        ],
      },
      hydrate_from_environment: false,
      preset_label: 'Sample: OpenThor PV + BESS + P2X + EV Hub',
    },
  },
]

export const DHN_SAMPLE_PRESETS: NamedSamplePreset<DistrictHeatingRequest>[] = [
  {
    id: 'openthor-5gdhc',
    label: 'Sample: OpenThor 5GDHC Ambient Loop (25/15 °C)',
    description: 'Ultra-low-temperature 5GDHC twin-pipe district loop compared against 3GDH 80/50 °C baseline.',
    payload: {
      nodes: [
        { id: 'central_plant', type: 'source' },
        { id: 'junction_core', type: 'junction' },
        { id: 'sub_research', type: 'substation' },
        { id: 'sub_labs', type: 'substation' },
        { id: 'sub_residential', type: 'substation' },
      ],
      segments: [
        {
          id: 'trunk_main',
          from_node: 'central_plant',
          to_node: 'junction_core',
          length_m: 380,
          inner_diameter_m: 0.16,
          configuration: 'twin',
        },
        {
          id: 'branch_research',
          from_node: 'junction_core',
          to_node: 'sub_research',
          length_m: 240,
          inner_diameter_m: 0.11,
          configuration: 'twin',
        },
        {
          id: 'branch_labs',
          from_node: 'junction_core',
          to_node: 'sub_labs',
          length_m: 310,
          inner_diameter_m: 0.10,
          configuration: 'twin',
        },
        {
          id: 'branch_residential',
          from_node: 'junction_core',
          to_node: 'sub_residential',
          length_m: 290,
          inner_diameter_m: 0.10,
          configuration: 'twin',
        },
      ],
      substation_demands_kw: {
        sub_research: [95, 92, 90, 92, 98, 115, 135, 145, 140, 128, 118, 110, 108, 112, 118, 125, 135, 140, 132, 122, 112, 105, 100, 96],
        sub_labs: [70, 68, 68, 70, 74, 85, 100, 110, 108, 98, 92, 88, 86, 90, 94, 98, 104, 108, 100, 92, 85, 78, 74, 72],
        sub_residential: [60, 58, 56, 56, 62, 78, 96, 104, 94, 82, 76, 72, 70, 72, 76, 84, 98, 108, 106, 98, 88, 78, 68, 62],
      },
      supply_temp_c: 25,
      return_temp_c: 15,
      ground_temp_c: 10,
      timestep_hours: 1.0,
      configuration: 'twin',
      include_timeseries: true,
      compare_3gdh_baseline: true,
      baseline_supply_temp_c: 80,
      baseline_return_temp_c: 50,
      preset_label: 'Sample: OpenThor 5GDHC Ambient Loop (25/15 °C)',
    },
  },
  {
    id: 'chalmers-4gdh',
    label: 'Sample: Chalmers 4GDH Low-Temp Loop (55/30 °C)',
    description: '4th-generation low-temperature campus district heating network vs 3GDH 80/50 °C reference.',
    payload: {
      nodes: [
        { id: 'chp_plant', type: 'source' },
        { id: 'j_north', type: 'junction' },
        { id: 'sub_east', type: 'substation' },
        { id: 'sub_west', type: 'substation' },
        { id: 'sub_south', type: 'substation' },
      ],
      segments: [
        {
          id: 'seg_trunk',
          from_node: 'chp_plant',
          to_node: 'j_north',
          length_m: 450,
          inner_diameter_m: 0.15,
          configuration: 'twin',
        },
        {
          id: 'seg_east',
          from_node: 'j_north',
          to_node: 'sub_east',
          length_m: 280,
          inner_diameter_m: 0.10,
          configuration: 'twin',
        },
        {
          id: 'seg_west',
          from_node: 'j_north',
          to_node: 'sub_west',
          length_m: 320,
          inner_diameter_m: 0.10,
          configuration: 'twin',
        },
        {
          id: 'seg_south',
          from_node: 'chp_plant',
          to_node: 'sub_south',
          length_m: 360,
          inner_diameter_m: 0.11,
          configuration: 'single_pair',
        },
      ],
      substation_demands_kw: {
        sub_east: [130, 128, 126, 128, 134, 150, 170, 185, 178, 165, 152, 144, 140, 144, 152, 162, 174, 180, 170, 158, 148, 140, 136, 132],
        sub_west: [110, 108, 106, 108, 114, 128, 145, 156, 150, 138, 128, 122, 120, 122, 128, 136, 148, 154, 146, 136, 126, 120, 116, 112],
        sub_south: [95, 92, 90, 92, 98, 112, 128, 138, 132, 120, 112, 106, 104, 108, 114, 122, 132, 138, 130, 120, 112, 106, 102, 98],
      },
      supply_temp_c: 55,
      return_temp_c: 30,
      ground_temp_c: 8,
      timestep_hours: 1.0,
      configuration: 'twin',
      include_timeseries: true,
      compare_3gdh_baseline: true,
      baseline_supply_temp_c: 80,
      baseline_return_temp_c: 50,
      preset_label: 'Sample: Chalmers 4GDH Low-Temp Loop (55/30 °C)',
    },
  },
]
