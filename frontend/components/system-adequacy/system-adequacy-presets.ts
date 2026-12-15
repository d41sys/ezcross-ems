import type {
  ElccSynergyRequest,
  LdesDunkelflauteRequest,
  LdesTechnology,
  TelemetryIntegrityRequest,
  WindIec61400Request,
} from '@/lib/api/system-adequacy'

/**
 * Deterministic labelled sample scenarios for the four System Adequacy Studio engines.
 * Every scenario is explicitly badged as "Sample scenario (labelled)" in the UI.
 */

export function buildElccPreset(options: {
  environmentId: number | null
  countryCode: 'NL' | 'BE' | 'FR' | 'DE' | 'SE'
  metric: 'lole' | 'eens'
  dispatchMode: 'optimal' | 'greedy'
  bessDurationHours: number
}): ElccSynergyRequest {
  const horizon = 48
  const load_mw: number[] = []
  const pv_profile_mw: number[] = []
  const wind_profile_mw: number[] = []

  for (let h = 0; h < horizon; h += 1) {
    const hour = h % 24
    const dayBoost = h >= 24 ? 3.5 : 0.0
    const eveningPeak = hour >= 17 && hour <= 21 ? 18.0 : 0.0
    const load =
      68.0 +
      dayBoost +
      19.0 * Math.sin((Math.PI * Math.max(0, hour - 6)) / 14) +
      eveningPeak
    load_mw.push(Number(load.toFixed(2)))

    const pv =
      hour >= 6 && hour <= 18
        ? Math.max(0, 26.0 * Math.sin((Math.PI * (hour - 6)) / 12) * (h >= 24 ? 0.85 : 1.0))
        : 0.0
    pv_profile_mw.push(Number(pv.toFixed(2)))

    const wind = Math.max(
      0,
      14.5 + 8.5 * Math.cos((2 * Math.PI * (hour - 2)) / 24 + (h >= 24 ? 0.6 : 0)),
    )
    wind_profile_mw.push(Number(wind.toFixed(2)))
  }

  const bessPowerMw = 14.0
  const bessEnergyMwh = Number((bessPowerMw * options.bessDurationHours).toFixed(2))

  return {
    environment_id: options.environmentId,
    load_mw,
    units: [
      { capacity_mw: 35.0, forced_outage_rate: 0.07, name: 'CCGT Block A' },
      { capacity_mw: 35.0, forced_outage_rate: 0.07, name: 'CCGT Block B' },
      { capacity_mw: 30.0, forced_outage_rate: 0.08, name: 'OCGT Peaker C' },
    ],
    pv_profile_mw,
    pv_nameplate_mw: 28.0,
    wind_profile_mw,
    wind_nameplate_mw: 24.0,
    bess: {
      power_mw: bessPowerMw,
      energy_mwh: bessEnergyMwh,
      charge_efficiency: 0.95,
      discharge_efficiency: 0.95,
      initial_soc_fraction: 0.5,
    },
    step_hours: 1.0,
    metric: options.metric,
    dispatch_mode: options.dispatchMode,
    country_code: options.countryCode,
    voll_eur_per_mwh: 10_000.0,
  }
}

export function buildLdesPreset(options: {
  environmentId: number | null
  technology: LdesTechnology
  gridImportLimitMw: number
}): LdesDunkelflauteRequest {
  const horizon = 168 // 7-day multi-week winter Dunkelflaute window
  const prices_eur_per_mwh: number[] = []
  const net_load_mw: number[] = []

  for (let t = 0; t < horizon; t += 1) {
    const hour = t % 24
    // 48-hour North-Sea winter Dunkelflaute event from hour 72 to hour 120
    const isDunkelflaute = t >= 72 && t < 120
    const diurnal = 20.0 * Math.sin((2 * Math.PI * (hour - 6)) / 24)
    const price = (isDunkelflaute ? 235.0 : 54.0) + diurnal
    prices_eur_per_mwh.push(Number(Math.max(8.0, price).toFixed(2)))

    const load =
      (isDunkelflaute ? 78.0 : 41.0) + 7.5 * Math.sin((2 * Math.PI * (hour - 8)) / 24)
    net_load_mw.push(Number(Math.max(12.0, load).toFixed(2)))
  }

  const base: LdesDunkelflauteRequest = {
    environment_id: options.environmentId,
    technology: options.technology,
    prices_eur_per_mwh,
    net_load_mw,
    grid_import_limit_mw: options.gridImportLimitMw,
    voll_eur_per_mwh: 3_000.0,
    dt_hours: 1.0,
    p_charge_max_mw: 25.0,
    p_discharge_max_mw: 25.0,
    initial_soc_fraction: 0.5,
    enforce_terminal_soc: true,
    compare_4h_bess: true,
    include_timeseries: true,
  }

  if (options.technology === 'phs') {
    return {
      ...base,
      volume_max_m3: 1_200_000.0,
      head_min_m: 180.0,
      head_max_m: 220.0,
      eta_pump: 0.88,
      eta_turbine: 0.90,
    }
  }
  if (options.technology === 'acaes') {
    return {
      ...base,
      cavern_volume_m3: 350_000.0,
      p_min_bar: 40.0,
      p_max_bar: 75.0,
      eta_compressor: 0.84,
      eta_expander: 0.86,
      eta_tes: 0.92,
    }
  }
  if (options.technology === 'gravity') {
    return {
      ...base,
      energy_capacity_mwh: 360.0,
      eta_charge: 0.88,
      eta_discharge: 0.88,
    }
  }
  return {
    ...base,
    energy_capacity_mwh: 420.0,
    eta_charge: 0.82,
    eta_discharge: 0.82,
  }
}

export function buildWindPreset(options: {
  environmentId: number | null
  turbineCount: number
  terrain: 'onshore' | 'offshore'
  curtailmentLimitKw: number | null
}): WindIec61400Request {
  const wind_speeds_m_s: number[] = []
  for (let h = 0; h < 48; h += 1) {
    const frontalWave = 8.4 + 3.6 * Math.sin((2 * Math.PI * h) / 24 - 0.6)
    const gust = 1.1 * Math.cos((2 * Math.PI * h) / 7)
    wind_speeds_m_s.push(Number(Math.max(1.5, frontalWave + gust).toFixed(2)))
  }

  return {
    environment_id: options.environmentId,
    wind_speeds_m_s,
    // Betz-compliant IEC 61400 3.0 MW / D = 126 m power curve
    power_curve: [
      [0.0, 0.0],
      [3.0, 0.0],
      [4.0, 120.0],
      [6.0, 480.0],
      [8.0, 1180.0],
      [10.0, 2250.0],
      [12.0, 3000.0],
      [25.0, 3000.0],
    ],
    timestep_hours: 1.0,
    turbine_count: options.turbineCount,
    rotor_diameter_m: 126.0,
    cut_in_speed_m_s: 3.0,
    cut_out_speed_m_s: 25.0,
    shear: {
      method: 'power_law',
      reference_height_m: 50.0,
      hub_height_m: 100.0,
      shear_exponent: options.terrain === 'offshore' ? 0.11 : 0.16,
    },
    air_density: {
      regulation_type: 'pitch_regulated',
      temperature_c: 10.0,
      altitude_m: 15.0,
    },
    jensen_wake: {
      thrust_coefficient_ct: 0.8,
      downwind_distances_m: [630.0, 1260.0],
      terrain: options.terrain,
    },
    curtailment_limit_kw: options.curtailmentLimitKw,
    include_timeseries: true,
  }
}

export function buildTelemetryPreset(options: {
  environmentId: number | null
  mode: 'clean' | 'stealth_drift' | 'kcl_spike'
}): TelemetryIntegrityRequest {
  const n = 48
  const dt = 1.0
  const etaCh = 0.95
  const etaDis = 0.95
  const eInit = 200.0

  const p_load_kw: number[] = []
  const p_pv_kw: number[] = []
  const p_bess_ch_kw: number[] = []
  const p_bess_dis_kw: number[] = []
  const p_grid_kw: number[] = []
  const e_bess_kwh: number[] = []
  const ground_truth_anomaly_mask: boolean[] = []

  let soc = eInit
  for (let t = 0; t < n; t += 1) {
    const hour = t % 24
    const load = 75.0 + 26.0 * Math.sin((2 * Math.PI * (hour - 7)) / 24)
    const pv =
      hour >= 6 && hour <= 18 ? 95.0 * Math.sin((Math.PI * (hour - 6)) / 12) : 0.0
    const ch = hour >= 10 && hour <= 14 ? 22.0 : 0.0
    const dis = hour >= 18 && hour <= 21 ? 20.0 : 0.0
    let grid = load + ch - pv - dis
    soc = soc + dt * (etaCh * ch - dis / etaDis)

    let reportedSoc = soc
    let isFault = false

    if (options.mode === 'stealth_drift' && t >= 20) {
      reportedSoc = soc + 1.65 * (t - 19)
      isFault = true
    } else if (options.mode === 'kcl_spike' && (t === 15 || t === 16 || t === 31)) {
      grid = grid + 18.0
      isFault = true
    }

    p_load_kw.push(Number(load.toFixed(4)))
    p_pv_kw.push(Number(pv.toFixed(4)))
    p_bess_ch_kw.push(Number(ch.toFixed(4)))
    p_bess_dis_kw.push(Number(dis.toFixed(4)))
    p_grid_kw.push(Number(grid.toFixed(4)))
    e_bess_kwh.push(Number(reportedSoc.toFixed(4)))
    ground_truth_anomaly_mask.push(isFault)
  }

  return {
    environment_id: options.environmentId,
    p_grid_kw,
    p_load_kw,
    p_pv_kw,
    p_bess_ch_kw,
    p_bess_dis_kw,
    e_bess_kwh,
    e_bess_init_kwh: eInit,
    dt_hours: dt,
    eta_ch: etaCh,
    eta_dis: etaDis,
    sigma_kcl_kw: 1.0,
    sigma_soc_kwh: 1.0,
    alpha: 0.01,
    k_slack: 0.5,
    h_threshold: 4.5,
    ground_truth_anomaly_mask,
  }
}
