'use client'

import { Badge } from '@/components/ui'
import type {
  ConductorPresetName,
  DynamicLineRatingRequest,
  PowerQualityHarmonicsRequest,
  SubstationDeferralRequest,
} from '@/lib/api/dso-deferral'

export const SAMPLE_SCENARIO_LABEL = 'Sample scenario (labelled)'

export function SampleScenarioBadge() {
  return (
    <Badge variant="info" size="sm">
      {SAMPLE_SCENARIO_LABEL}
    </Badge>
  )
}

export const CONDUCTOR_OPTIONS: { value: ConductorPresetName; label: string }[] = [
  { value: 'drake_795_acsr', label: 'Drake 795 kcmil ACSR (weathered, 110 kV)' },
  { value: 'drake_795_acsr_new', label: 'Drake 795 kcmil ACSR (new bright, 110 kV)' },
  { value: 'hawk_477_acsr', label: 'Hawk 477 kcmil ACSR (sub-transmission, 110 kV)' },
  { value: 'cardinal_954_acsr', label: 'Cardinal 954 kcmil ACSR (heavy corridor, 220 kV)' },
]

export const DEFAULT_SUBSTATION_PRESET: SubstationDeferralRequest = {
  transformers: [
    { id: 'T1', rated_mva: 25.0, impedance_pu: 0.1, cooling_mode: 'ONAN' },
    { id: 'T2', rated_mva: 25.0, impedance_pu: 0.1, cooling_mode: 'ONAN' },
  ],
  load_mw: [
    15.0, 14.2, 13.8, 13.5, 14.0, 15.8,
    18.5, 22.0, 25.0, 26.2, 25.8, 25.0,
    24.5, 24.8, 26.0, 28.5, 31.5, 33.8,
    34.5, 33.2, 30.0, 26.0, 21.0, 17.5,
  ],
  power_factor: 0.95,
  ambient_temp_c: [
    15.0, 14.5, 14.0, 13.8, 14.0, 15.0,
    16.5, 18.0, 20.0, 22.0, 24.0, 25.5,
    26.5, 27.0, 27.0, 26.5, 25.5, 24.0,
    22.5, 21.0, 19.5, 18.0, 16.8, 15.8,
  ],
  price_eur_per_mwh: [
    45.0, 40.0, 38.0, 38.0, 42.0, 55.0,
    75.0, 95.0, 110.0, 100.0, 88.0, 82.0,
    78.0, 80.0, 92.0, 120.0, 155.0, 185.0,
    195.0, 170.0, 130.0, 95.0, 70.0, 55.0,
  ],
  dt_hours: 1.0,
  bess: {
    energy_capacity_mwh: 24.0,
    max_power_mw: 8.0,
    charge_efficiency: 0.95,
    discharge_efficiency: 0.95,
    soc_min_fraction: 0.1,
    soc_max_fraction: 0.9,
    soc_init_fraction: 0.5,
    cyclic_soc: true,
    degradation_cost_eur_per_mwh: 5.0,
    annual_degradation_rate: 0.02,
  },
  economics: {
    upgrade_capex_eur: 6_500_000,
    load_growth_cagr: 0.04,
    planning_horizon_years: 15,
    discount_rate: 0.06,
    bess_capex_eur_per_mwh: 250_000,
    bess_capex_eur_per_mw: 150_000,
    bess_opex_eur_per_mw_year: 10_000,
  },
  sharing_mode: 'impedance',
  compliance_mode: 'n_minus_1',
  bess_unity_pf: true,
  include_timeseries: true,
}

export const DEFAULT_DLR_PRESET: DynamicLineRatingRequest = {
  conductor: 'drake_795_acsr',
  voltage_kv: 110.0,
  n_conductors_per_phase: 1,
  t_max_c: 100.0,
  elevation_m: 120.0,
  ambient_temp_c: [
    6.0, 5.5, 5.0, 5.0, 5.5, 6.5,
    8.0, 10.0, 12.0, 13.5, 15.0, 16.0,
    16.5, 17.0, 16.5, 15.5, 14.0, 12.5,
    11.0, 9.5, 8.5, 7.5, 7.0, 6.5,
  ],
  wind_speed_m_per_s: [
    5.2, 5.8, 6.4, 6.0, 5.5, 4.8,
    4.2, 3.8, 4.5, 5.6, 6.8, 7.5,
    8.0, 7.6, 6.9, 6.2, 5.4, 4.8,
    5.2, 6.0, 6.5, 6.2, 5.8, 5.4,
  ],
  wind_angle_deg: [
    78, 82, 85, 80, 75, 70,
    65, 60, 70, 78, 84, 88,
    90, 85, 80, 76, 72, 68,
    74, 80, 84, 82, 78, 75,
  ],
  solar_irradiance_w_m2: [
    0, 0, 0, 0, 0, 20,
    110, 240, 390, 520, 610, 670,
    680, 640, 550, 420, 270, 130,
    30, 0, 0, 0, 0, 0,
  ],
  generation_mw: [
    210, 225, 245, 240, 230, 215,
    205, 195, 215, 240, 265, 285,
    295, 290, 275, 260, 240, 220,
    230, 250, 260, 255, 240, 225,
  ],
  timestep_hours: 1.0,
  power_factor: 0.98,
  electricity_price_eur_per_mwh: 72.0,
  co2_intensity_kg_per_mwh: 260.0,
  wind_speed_derate_factor: 0.85,
  ambient_temp_margin_c: 2.0,
  solar_margin_factor: 1.05,
  rating_confidence_factor: 0.95,
  i_terminal_limit_a: null,
  include_timeseries: true,
}

export const DEFAULT_HARMONICS_PRESET: PowerQualityHarmonicsRequest = {
  p_kw: [
    640, 620, 610, 605, 630, 700,
    820, 940, 1020, 1060, 1040, 1000,
    980, 1010, 1050, 1080, 1040, 960,
    880, 810, 760, 720, 680, 650,
  ],
  q_kvar: [
    390, 380, 370, 365, 385, 440,
    530, 610, 665, 690, 675, 640,
    625, 650, 685, 705, 670, 610,
    550, 500, 460, 435, 410, 395,
  ],
  v_ll_kv: 10.0,
  s_sc_mva: 80.0,
  x_over_r: 5.0,
  step_hours: 1.0,
  harmonic_spectrum_ratios: {
    5: 0.14,
    7: 0.09,
    11: 0.05,
    13: 0.03,
  },
  transformer_rated_kva: 1250.0,
  transformer_pec_r: 0.15,
  tan_phi_inductive_limit: 0.33,
  tan_phi_capacitive_limit: 0.0,
  reactive_penalty_eur_per_kvarh: 0.045,
  energy_price_eur_per_kwh: 0.16,
  apparent_demand_charge_eur_per_kva: 8.0,
  cap_step_kvar: 100.0,
  cap_num_steps: 4,
  statcom_max_kvar: 250.0,
  loss_kw_per_kvar: 0.002,
  apf_max_current_a: 20.0,
  apf_efficiency: 0.95,
  apf_loss_factor: 0.005,
  apf_mode: 'proportional',
  apf_cost_gated: false,
  include_timeseries: true,
}
