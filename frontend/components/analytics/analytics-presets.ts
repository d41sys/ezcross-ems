/**
 * Pure preset payload builders and ECharts option factories for Research Analytics Studio.
 */

import type { EChartsOption } from 'echarts'

import type {
  BatteryChemistry,
  BatteryDegradationRequest,
  BatteryDegradationResponse,
  CapacitySweepRequest,
  CapacitySweepResponse,
  CarbonAccountingRequest,
  CarbonAccountingResponse,
  CarbonCountry,
  ConformalMethod,
  ConformalMode,
  ConformalPriceForecastRequest,
  ConformalPriceForecastResponse,
  IpmvpGranularity,
  IpmvpModelType,
  IpmvpMvRequest,
  IpmvpMvResponse,
  OpenAdrDrRequest,
  OpenAdrDrResponse,
} from '@/lib/api/research-analytics'

// ── Synthetic Reference Presets ──────────────────────────────────────────────

export function buildCarbonPreset(params: {
  country: CarbonCountry
  simulationId: number | null
  contractedGcSharePct: number
  gridIntensityScale: number
}): CarbonAccountingRequest {
  if (params.simulationId !== null) {
    return {
      simulation_id: params.simulationId,
      country: params.country,
      interval_minutes: 60,
    }
  }

  const demand = [
    18, 16, 15, 15, 16, 20, 28, 38, 46, 52, 56, 58, 57, 54, 50, 48, 52, 56, 46, 36, 28, 24, 21, 19,
  ]
  const pv = [
    0, 0, 0, 0, 0, 2, 10, 24, 38, 50, 58, 62, 60, 54, 44, 30, 16, 5, 0, 0, 0, 0, 0, 0,
  ]
  const controlledImport = demand.map((d, i) => Math.max(0, Number((d - pv[i] * 0.85).toFixed(2))))
  const controlledExport = demand.map((d, i) => Math.max(0, Number((pv[i] * 0.85 - d).toFixed(2))))
  const selfCfe = demand.map((d, i) => Math.max(0, Number(Math.min(d, pv[i] * 0.85).toFixed(2))))
  const gcFactor = Math.max(0, Math.min(1, params.contractedGcSharePct / 100))
  const contractedGc = controlledImport.map((imp) => Number((imp * gcFactor).toFixed(2)))

  // Diurnal grid intensity profile (lower midday solar, higher evening ramp)
  const baseIntensity: Record<CarbonCountry, number> = {
    NL: 328,
    SE: 13,
    BE: 167,
    DE: 380,
    EU: 251,
  }
  const ref = baseIntensity[params.country] * params.gridIntensityScale
  const hourlyIntensity = demand.map((_, hr) => {
    const wave = 1 - 0.25 * Math.sin(((hr - 6) * Math.PI) / 12)
    return Math.max(5, Number((ref * wave).toFixed(1)))
  })

  return {
    country: params.country,
    interval_minutes: 60,
    baseline: {
      demand_kwh: demand,
      grid_import_kwh: demand,
    },
    controlled: {
      demand_kwh: demand,
      grid_import_kwh: controlledImport,
      grid_export_kwh: controlledExport,
      self_consumed_cfe_kwh: selfCfe,
      contracted_gc_kwh: contractedGc,
    },
    grid_avg_factor_g_per_kwh: hourlyIntensity,
    marginal_factor_g_per_kwh: hourlyIntensity.map((v) => Number((v * 1.25).toFixed(1))),
  }
}

export function buildBatteryDegradationPreset(params: {
  chemistry: BatteryChemistry
  simulationId: number | null
  capacityKwh: number
  ambientTempC: number
  capexEurPerKwh: number
  projectLifeYears: number
}): BatteryDegradationRequest {
  if (params.simulationId !== null) {
    return {
      simulation_id: params.simulationId,
      chemistry: params.chemistry,
      capacity_kwh: params.capacityKwh,
      ambient_temp_c: params.ambientTempC,
      capex_eur_per_kwh: params.capexEurPerKwh,
      project_life_years: params.projectLifeYears,
    }
  }

  // 7-day representative diurnal BESS cycling profile (168 hourly points)
  const dayShape = [
    0.45, 0.42, 0.39, 0.36, 0.34, 0.32, 0.35, 0.44, 0.58, 0.72, 0.84, 0.90,
    0.88, 0.84, 0.78, 0.68, 0.54, 0.38, 0.24, 0.18, 0.22, 0.30, 0.38, 0.44,
  ]
  const socSeries: number[] = []
  for (let day = 0; day < 7; day += 1) {
    for (let hr = 0; hr < 24; hr += 1) {
      const jitter = ((day * 7 + hr) % 5 - 2) * 0.015
      socSeries.push(Math.max(0.1, Math.min(0.95, Number((dayShape[hr] + jitter).toFixed(3)))))
    }
  }

  return {
    soc_series: socSeries,
    dt_hours: 1.0,
    capacity_kwh: params.capacityKwh,
    chemistry: params.chemistry,
    ambient_temp_c: params.ambientTempC,
    capex_eur_per_kwh: params.capexEurPerKwh,
    project_life_years: params.projectLifeYears,
  }
}

export function buildCapacitySweepPreset(params: {
  pvMinKwp: number
  pvMaxKwp: number
  pvSteps: number
  bessMinKwh: number
  bessMaxKwh: number
  bessSteps: number
  importTariff: number
  exportTariff: number
  demandCharge: number
}): CapacitySweepRequest {
  const loadKw = [
    18, 16, 15, 15, 16, 20, 28, 42, 55, 62, 65, 68, 66, 64, 60, 58, 56, 48, 36, 28, 24, 22, 20, 19,
  ]
  const pvUnit = [
    0, 0, 0, 0, 0, 0.02, 0.10, 0.26, 0.46, 0.65, 0.79, 0.86, 0.88, 0.82, 0.70, 0.52, 0.31, 0.12,
    0.02, 0, 0, 0, 0, 0,
  ]

  return {
    load_kw: loadKw,
    pv_unit_profile_kw_per_kwp: pvUnit,
    pv_min_kwp: params.pvMinKwp,
    pv_max_kwp: params.pvMaxKwp,
    pv_steps: params.pvSteps,
    bess_min_kwh: params.bessMinKwh,
    bess_max_kwh: params.bessMaxKwh,
    bess_steps: params.bessSteps,
    import_tariff_eur_per_kwh: params.importTariff,
    export_tariff_eur_per_kwh: params.exportTariff,
    demand_charge_eur_per_kw_year: params.demandCharge,
    dt_hours: 1.0,
  }
}

export function buildConformalPricePreset(params: {
  method: ConformalMethod
  mode: ConformalMode
  alpha: number
  bessCapacityKwh: number
  bessPowerKw: number
}): { request: ConformalPriceForecastRequest; actualSeries: number[] } {
  const synthPrice = (idx: number): number => {
    const hr = idx % 24
    const morningPeak = 28 * Math.exp(-((hr - 8) ** 2) / 6)
    const eveningPeak = 42 * Math.exp(-((hr - 19) ** 2) / 7)
    const solarDip = -22 * Math.exp(-((hr - 13) ** 2) / 5)
    return 62 + morningPeak + eveningPeak + solarDip
  }

  const synthNoise = (idx: number): number => {
    // Deterministic heavy-tail-like residual pattern
    const base = Math.sin(idx * 1.7) * 6.5 + Math.cos(idx * 0.9) * 4.0
    const spike = idx % 19 === 11 ? 18.0 : idx % 23 === 13 ? -14.0 : 0.0
    return base + spike
  }

  const bess = {
    capacity_kwh: params.bessCapacityKwh,
    max_charge_kw: params.bessPowerKw,
    max_discharge_kw: params.bessPowerKw,
    dt_hours: 1.0,
  }

  if (params.method === 'split') {
    const nCal = 96
    const nTest = 24
    const yHatCal = Array.from({ length: nCal }, (_, i) => Number(synthPrice(i).toFixed(2)))
    const yCal = yHatCal.map((p, i) => Number((p + synthNoise(i)).toFixed(2)))
    const yHatTest = Array.from({ length: nTest }, (_, i) =>
      Number((synthPrice(nCal + i) + 3.0).toFixed(2)),
    )
    const yTest = yHatTest.map((p, i) => Number((p + synthNoise(nCal + i)).toFixed(2)))

    return {
      request: {
        method: 'split',
        mode: params.mode === 'cqr' ? 'asymmetric' : params.mode,
        alpha: params.alpha,
        y_cal: yCal,
        y_hat_cal: yHatCal,
        y_hat_test: yHatTest,
        y_test: yTest,
        bess,
      },
      actualSeries: yTest,
    }
  }

  const nStream = 72
  const yHat = Array.from({ length: nStream }, (_, i) => Number(synthPrice(i).toFixed(2)))
  const yActual = yHat.map((p, i) => {
    const drift = i >= 48 ? 10.0 : 0.0
    return Number((p + drift + synthNoise(i)).toFixed(2))
  })

  return {
    request: {
      method: params.method,
      mode: params.mode === 'cqr' ? 'asymmetric' : params.mode,
      alpha: params.alpha,
      y_actual: yActual,
      y_hat: yHat,
      gamma: params.method === 'aci' ? 0.08 : undefined,
      window_size: 24,
      decay: params.method === 'rolling' ? 0.94 : 1.0,
      bess,
    },
    actualSeries: yActual,
  }
}

export function buildIpmvpPreset(params: {
  modelType: IpmvpModelType
  granularity: IpmvpGranularity
  floorAreaM2: number
  savingsTargetPct: number
}): IpmvpMvRequest {
  const baseTemps = [2.0, 3.8, 6.9, 10.8, 15.1, 18.9, 21.6, 21.1, 17.4, 12.5, 7.2, 3.4]
  const synthBase = (t: number, idx: number): number => {
    const noise = ((idx % 3) - 1) * 14
    if (params.modelType === '3P_C') {
      return 1250 + 55 * Math.max(0, t - 16.5) + noise
    }
    if (params.modelType === '5P') {
      return 1150 + 48 * Math.max(0, 14.5 - t) + 52 * Math.max(0, t - 19.0) + noise
    }
    if (params.modelType === '2P') {
      return 2100 - 42 * t + noise
    }
    return 1100 + 52 * Math.max(0, 16.0 - t) + noise
  }

  const baseEnergy = baseTemps.map((t, i) => Number(synthBase(t, i).toFixed(1)))
  const repTemps = [2.6, 4.5, 7.5, 11.4, 15.6, 19.5, 22.0, 20.5, 16.8, 12.0, 6.8, 3.1]
  const factor = Math.max(0.4, 1 - params.savingsTargetPct / 100)
  const repEnergy = repTemps.map((t, i) => Number((synthBase(t, i) * factor).toFixed(1)))

  return {
    baseline_temp_c: baseTemps,
    baseline_energy_kwh: baseEnergy,
    reporting_temp_c: repTemps,
    reporting_energy_kwh: repEnergy,
    model_type: params.modelType,
    granularity: params.granularity,
    enpi_denominator: params.floorAreaM2,
  }
}

export function buildOpenAdrDrPreset(params: {
  eventStartStep: number
  eventEndStep: number
  committedReductionKw: number
  energyPaymentEurPerKwh: number
  xDays: number
  yDays: number
  useAdjustedCbl: boolean
}): OpenAdrDrRequest {
  const baseDay = [
    78, 80, 82, 86, 92, 102, 112, 118, 124, 128, 125, 120, 114, 106, 96, 88,
  ]
  const historicalDays = Array.from({ length: Math.max(params.yDays, 5) }, (_, idx) => ({
    day_id: `2026-06-0${idx + 1}`,
    load_kw: baseDay.map((v) => Number((v + idx * 2.1).toFixed(1))),
  }))

  const deliveredKw = params.committedReductionKw * 1.08
  const meteredLoad = baseDay.map((v, step) => {
    const eventDayDrift = v + 5.0
    if (step >= params.eventStartStep && step < params.eventEndStep) {
      return Number(Math.max(20, eventDayDrift - deliveredKw).toFixed(1))
    }
    if (step === params.eventEndStep) {
      return Number((eventDayDrift + 6.0).toFixed(1))
    }
    return Number(eventDayDrift.toFixed(1))
  })

  const adjSteps = Array.from({ length: Math.min(4, params.eventStartStep) }, (_, idx) =>
    params.eventStartStep - Math.min(4, params.eventStartStep) + idx,
  )

  return {
    site_net_import_kw: meteredLoad,
    metered_load_kw: meteredLoad,
    dt_hours: 0.25,
    event_start_step: params.eventStartStep,
    event_end_step: params.eventEndStep,
    committed_reduction_kw: params.committedReductionKw,
    energy_payment_eur_per_kwh: params.energyPaymentEurPerKwh,
    capacity_payment_eur_per_kw: 2.5,
    under_delivery_penalty_eur_per_kwh: 0.4,
    x_days: Math.min(params.xDays, params.yDays),
    y_days: params.yDays,
    use_adjusted_cbl: params.useAdjustedCbl,
    adjustment_window_steps: adjSteps.length > 0 ? adjSteps : undefined,
    events: [
      {
        event_id: 'evt-openadr3-peak-01',
        program_id: 'nl-gopacs-dr',
        priority: 1,
        opt_state: 'opt_in',
        intervals: [
          {
            start_step: params.eventStartStep,
            end_step: params.eventEndStep,
            payloads: [
              {
                type: 'IMPORT_CAPACITY_LIMIT',
                values: [Math.max(40, Math.round(125 - params.committedReductionKw))],
              },
            ],
          },
        ],
      },
    ],
    historical_days: historicalDays,
  }
}

// ── ECharts Option Builders ──────────────────────────────────────────────────

export function buildCarbonChartOption(data: CarbonAccountingResponse): EChartsOption {
  const s2 = data.scope2_dual_reporting
  const mef = data.consequential_mef
  return {
    tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
    legend: { top: 0 },
    grid: { left: 56, right: 20, top: 44, bottom: 32 },
    xAxis: {
      type: 'category',
      data: ['Scope 2 Location', 'Scope 2 Market', 'Consequential MEF'],
    },
    yAxis: { type: 'value', name: 'kg CO₂eq', nameGap: 14 },
    series: [
      {
        name: 'Baseline',
        type: 'bar',
        barMaxWidth: 36,
        itemStyle: { color: '#4e79a7', borderRadius: [4, 4, 0, 0] },
        data: [
          Number(s2.baseline.location_based.emissions_kg.toFixed(1)),
          Number(s2.baseline.market_based.emissions_kg.toFixed(1)),
          Number(mef.baseline_emissions_kg.toFixed(1)),
        ],
      },
      {
        name: 'Controlled EMS',
        type: 'bar',
        barMaxWidth: 36,
        itemStyle: { color: '#0B6E3B', borderRadius: [4, 4, 0, 0] },
        data: [
          Number(s2.controlled.location_based.emissions_kg.toFixed(1)),
          Number(s2.controlled.market_based.emissions_kg.toFixed(1)),
          Number(mef.controlled_emissions_kg.toFixed(1)),
        ],
      },
    ],
  }
}

export function buildBatterySohChartOption(data: BatteryDegradationResponse): EChartsOption {
  const years = data.soh_trajectory.map((pt) => `Yr ${pt.year}`)
  const sohPct = data.soh_trajectory.map((pt) => Number((pt.soh * 100).toFixed(2)))
  const eolPct = Number((data.aging.eol_soh * 100).toFixed(1))

  return {
    tooltip: { trigger: 'axis' },
    grid: { left: 54, right: 24, top: 36, bottom: 32 },
    xAxis: { type: 'category', data: years },
    yAxis: {
      type: 'value',
      name: 'SoH (%)',
      nameGap: 14,
      min: Math.max(50, Math.floor(Math.min(...sohPct, eolPct) - 5)),
      max: 100,
    },
    series: [
      {
        name: `SoH (${data.summary.chemistry})`,
        type: 'line',
        smooth: true,
        lineStyle: { color: '#0B6E3B', width: 2 },
        itemStyle: { color: '#0B6E3B' },
        areaStyle: { color: 'rgba(11, 110, 59, 0.12)' },
        data: sohPct,
        markLine: {
          silent: true,
          lineStyle: { color: '#e15759', type: 'dashed', width: 1.5 },
          data: [{ yAxis: eolPct, name: `EoL (${eolPct}%)` }],
        },
      },
    ],
  }
}

export function buildRainflowHistogramOption(data: BatteryDegradationResponse): EChartsOption {
  const bins = ['0-10%', '10-25%', '25-50%', '50-75%', '75-100%']
  const counts = [0, 0, 0, 0, 0]
  for (const cycle of data.rainflow.cycles) {
    const dodPct = cycle.dod * 100
    const idx = dodPct < 10 ? 0 : dodPct < 25 ? 1 : dodPct < 50 ? 2 : dodPct < 75 ? 3 : 4
    counts[idx] += cycle.weight
  }

  return {
    tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
    grid: { left: 54, right: 24, top: 36, bottom: 44 },
    xAxis: { type: 'category', data: bins, name: 'DoD Band', nameLocation: 'middle', nameGap: 26 },
    yAxis: { type: 'value', name: 'Weighted Cycles', nameGap: 14 },
    series: [
      {
        name: 'Rainflow Cycles',
        type: 'bar',
        barMaxWidth: 38,
        itemStyle: { color: '#4e79a7', borderRadius: [4, 4, 0, 0] },
        data: counts.map((v) => Number(v.toFixed(2))),
      },
    ],
  }
}

export type SweepHeatmapMetric =
  | 'annualized_total_cost_eur'
  | 'self_sufficiency_pct'
  | 'npv_eur'
  | 'peak_import_kw'

export function buildCapacitySweepHeatmapOption(
  data: CapacitySweepResponse,
  metric: SweepHeatmapMetric,
): EChartsOption {
  const matrix = data.matrices[metric]
  const points: [number, number, number][] = []
  let minVal = Number.POSITIVE_INFINITY
  let maxVal = Number.NEGATIVE_INFINITY

  for (let pvIdx = 0; pvIdx < data.pv_capacities_kwp.length; pvIdx += 1) {
    for (let bessIdx = 0; bessIdx < data.bess_capacities_kwh.length; bessIdx += 1) {
      const raw = matrix[pvIdx]?.[bessIdx] ?? 0
      const val = Number(raw.toFixed(1))
      points.push([bessIdx, pvIdx, val])
      if (val < minVal) minVal = val
      if (val > maxVal) maxVal = val
    }
  }
  if (!Number.isFinite(minVal)) {
    minVal = 0
    maxVal = 1
  }
  if (minVal === maxVal) {
    maxVal = minVal + 1
  }

  const lowerIsBetter = metric === 'annualized_total_cost_eur' || metric === 'peak_import_kw'
  // DESIGN.md locked palette: primary green -> PV gold -> load coral
  const colorRange = lowerIsBetter
    ? ['#0B6E3B', '#e0a912', '#e15759']
    : ['#e15759', '#e0a912', '#0B6E3B']

  return {
    tooltip: { position: 'top' },
    grid: { left: 72, right: 24, top: 20, bottom: 56 },
    xAxis: {
      type: 'category',
      name: 'BESS (kWh)',
      nameLocation: 'middle',
      nameGap: 28,
      data: data.bess_capacities_kwh.map((v) => `${v}`),
      splitArea: { show: true },
    },
    yAxis: {
      type: 'category',
      name: 'PV (kWp)',
      data: data.pv_capacities_kwp.map((v) => `${v}`),
      splitArea: { show: true },
    },
    visualMap: {
      min: minVal,
      max: maxVal,
      calculable: true,
      orient: 'horizontal',
      left: 'center',
      bottom: 0,
      inRange: { color: colorRange },
    },
    series: [
      {
        name: metric,
        type: 'heatmap',
        data: points,
        label: { show: points.length <= 36 },
        emphasis: { itemStyle: { shadowBlur: 8 } },
      },
    ],
  }
}

export function buildConformalFanChartOption(
  data: ConformalPriceForecastResponse,
  actualSeries: number[],
): EChartsOption {
  const preds = data.conformal.predictions
  const lower = preds ? preds.lower : (data.conformal.lower ?? [])
  const point = preds ? preds.point : (data.conformal.point ?? [])
  const upper = preds ? preds.upper : (data.conformal.upper ?? [])
  const labels = point.map((_, i) => `H+${i + 1}`)
  const bandSpan = upper.map((hi, i) => Number(Math.max(0, hi - (lower[i] ?? hi)).toFixed(2)))

  return {
    tooltip: { trigger: 'axis' },
    legend: { top: 0 },
    grid: { left: 56, right: 20, top: 36, bottom: 32 },
    xAxis: { type: 'category', data: labels },
    yAxis: { type: 'value', name: 'EUR/MWh' },
    series: [
      {
        name: 'Lower Bound (p_lo)',
        type: 'line',
        stack: 'conformal-band',
        lineStyle: { width: 1, type: 'dashed' },
        symbol: 'none',
        data: lower.map((v) => Number(v.toFixed(2))),
      },
      {
        name: 'Conformal Interval',
        type: 'line',
        stack: 'conformal-band',
        lineStyle: { opacity: 0 },
        areaStyle: { opacity: 0.2 },
        symbol: 'none',
        data: bandSpan,
      },
      {
        name: 'Upper Bound (p_hi)',
        type: 'line',
        lineStyle: { width: 1, type: 'dashed' },
        symbol: 'none',
        data: upper.map((v) => Number(v.toFixed(2))),
      },
      {
        name: 'Point Forecast',
        type: 'line',
        smooth: true,
        lineStyle: { width: 2 },
        data: point.map((v) => Number(v.toFixed(2))),
      },
      ...(actualSeries.length === point.length
        ? [
            {
              name: 'Realized Price',
              type: 'scatter' as const,
              symbolSize: 6,
              data: actualSeries.map((v) => Number(v.toFixed(2))),
            },
          ]
        : []),
    ],
  }
}

export function buildIpmvpCusumChartOption(data: IpmvpMvResponse): EChartsOption {
  const rep = data.reporting_savings
  const labels = rep.cusum_kwh.map((_, idx) =>
    data.granularity === 'monthly' ? `M${idx + 1}` : `H${idx + 1}`,
  )

  return {
    tooltip: { trigger: 'axis' },
    legend: { top: 0 },
    grid: { left: 60, right: 60, top: 44, bottom: 32 },
    xAxis: { type: 'category', data: labels },
    yAxis: [
      { type: 'value', name: 'Energy (kWh)', nameGap: 14 },
      { type: 'value', name: 'CUSUM (kWh)', nameGap: 14 },
    ],
    series: [
      {
        name: 'Adjusted Baseline',
        type: 'bar',
        barMaxWidth: 22,
        itemStyle: { color: '#4e79a7', borderRadius: [4, 4, 0, 0] },
        data: rep.adjusted_baseline_kwh.map((v) => Number(v.toFixed(1))),
      },
      {
        name: 'Reporting Energy',
        type: 'bar',
        barMaxWidth: 22,
        itemStyle: { color: '#0B6E3B', borderRadius: [4, 4, 0, 0] },
        data: rep.reporting_energy_kwh.map((v) => Number(v.toFixed(1))),
      },
      {
        name: 'CUSUM Avoided Energy',
        type: 'line',
        yAxisIndex: 1,
        smooth: true,
        lineStyle: { width: 2.5, color: '#e0a912' },
        itemStyle: { color: '#e0a912' },
        data: rep.cusum_kwh.map((v) => Number(v.toFixed(1))),
      },
    ],
  }
}

export function buildOpenAdrDrChartOption(
  data: OpenAdrDrResponse,
  meteredLoadKw: number[],
): EChartsOption {
  const labels = meteredLoadKw.map((_, idx) => `T${idx}`)
  const cblSeries = data.cbl.adjusted_cbl_kw.map((v) => Number(v.toFixed(1)))
  const doeLimit = data.event_resolution.import_capacity_limit_kw.map((v) =>
    v === null ? null : Number(v.toFixed(1)),
  )

  return {
    tooltip: { trigger: 'axis' },
    legend: { top: 0 },
    grid: { left: 56, right: 20, top: 44, bottom: 32 },
    xAxis: { type: 'category', data: labels },
    yAxis: { type: 'value', name: 'Power (kW)', nameGap: 14 },
    series: [
      {
        name: 'Adjusted High-X-of-Y CBL',
        type: 'line',
        lineStyle: { width: 2, type: 'dashed', color: '#4e79a7' },
        itemStyle: { color: '#4e79a7' },
        data: cblSeries,
      },
      {
        name: 'Metered Load',
        type: 'line',
        lineStyle: { width: 2.5, color: '#0B6E3B' },
        itemStyle: { color: '#0B6E3B' },
        areaStyle: { color: 'rgba(11, 110, 59, 0.12)' },
        data: meteredLoadKw.map((v) => Number(v.toFixed(1))),
        markArea: {
          silent: true,
          itemStyle: { color: 'rgba(224, 169, 18, 0.14)' },
          data: [
            [
              { xAxis: `T${data.mv_settlement.event_start_step}`, name: 'DR Event' },
              { xAxis: `T${Math.max(data.mv_settlement.event_start_step, data.mv_settlement.event_end_step - 1)}` },
            ],
          ],
        },
      },
      {
        name: 'OpenADR DOE Limit',
        type: 'line',
        step: 'end',
        lineStyle: { width: 2, color: '#e15759' },
        itemStyle: { color: '#e15759' },
        data: doeLimit,
      },
    ],
  }
}
