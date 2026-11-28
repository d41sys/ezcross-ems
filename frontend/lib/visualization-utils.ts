/**
 * Pure helper utilities for the Visualization page.
 * Kept in a separate module so they can be unit-tested without rendering React.
 */

/** 8760 hourly labels for a non-leap year (matches fixture data year 2021). */
export const HOURLY_LABELS: string[] = (() => {
  const months = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']
  const days =   [31,    28,   31,    30,   31,   30,   31,   31,   30,   31,    30,   31]
  const labels: string[] = []
  for (let m = 0; m < 12; m++) {
    for (let d = 1; d <= days[m]; d++) {
      for (let h = 0; h < 24; h++) {
        labels.push(
          `${months[m]} ${String(d).padStart(2, '0')} ${String(h).padStart(2, '0')}:00`,
        )
      }
    }
  }
  return labels
})()

export const VIZ_MONTHS = [
  'Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun',
  'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec',
] as const

export const CHART_MODE_OPTIONS = [
  'Combined',
  'PV Demand P_Exchange',
  'Battery Charge/Discharge',
  'SoC',
] as const

export type ChartMode = (typeof CHART_MODE_OPTIONS)[number]

export interface ChartZoomWindow {
  start: number
  end: number
}

export type ChartLegendSelection = Record<string, boolean>

/** Number of hours in each calendar month for a non-leap year (total = 8 760). */
export const MONTH_HOURS = [744, 672, 744, 720, 744, 720, 744, 744, 720, 744, 720, 744] as const

/** Shape of the TROEF hourly time-series from EnvironmentRun.result_summary. */
export interface TroefSeries {
  demand: number[]
  pv: number[]
  grid_import: number[]
  grid_export: number[]
  battery_charge: number[]
  battery_discharge: number[]
  soc: number[]
  net_load: number[]
}

/** Monthly aggregated datum consumed by the ECharts visualisation card. */
export interface MonthlyChartDatum {
  month: string
  /** Average PV generation (kW) */
  pvGeneration: number
  /** Average demand / base-load (kW) */
  baseLoad: number
  /** Net power exchange with the grid (kW): import − export */
  powerExchange: number
  /** Average battery charge power (kW) */
  batteryCharge: number
  /** Average battery discharge power (kW), expressed as a negative value for plotting */
  batteryDischarge: number
  /** Average state-of-charge (%) */
  soc: number
}

/** Compute average of a numeric slice; returns 0 for empty inputs. */
function sliceAvg(arr: number[], start: number, end: number): number {
  if (!arr.length || end <= start) return 0
  const clamped = arr.slice(start, Math.min(end, arr.length))
  return clamped.length > 0 ? clamped.reduce((a, b) => a + b, 0) / clamped.length : 0
}

/**
 * Aggregate 8 760-element hourly arrays into 12 monthly `MonthlyChartDatum` objects.
 *
 * Shorter arrays (e.g. preview data) are handled gracefully — missing hours are
 * treated as 0 by the slice/avg logic.
 */
export function hourlyToMonthlyChartData(series: TroefSeries): MonthlyChartDatum[] {
  let offset = 0
  return VIZ_MONTHS.map((month, i) => {
    const hours = MONTH_HOURS[i]
    const start = offset
    const end = offset + hours
    offset = end

    const avgBatteryDischarge = sliceAvg(series.battery_discharge, start, end)

    return {
      month,
      pvGeneration: sliceAvg(series.pv, start, end),
      baseLoad: sliceAvg(series.demand, start, end),
      powerExchange:
        sliceAvg(series.grid_import, start, end) - sliceAvg(series.grid_export, start, end),
      batteryCharge: sliceAvg(series.battery_charge, start, end),
      batteryDischarge: avgBatteryDischarge === 0 ? 0 : -avgBatteryDischarge,
      soc: sliceAvg(series.soc, start, end),
    } satisfies MonthlyChartDatum
  })
}

/** KPI block (lowercase) as stored by the TROEF backend. */
interface TroefKpis {
  sc: number
  ss: number
  bess: number
  fp: number
  cap: number
  cost: number
}

/** Full per-simulation result block from a TROEF run. */
export interface TroefSimResult {
  kpis: TroefKpis
  series: TroefSeries
  hidden_fields: Record<string, unknown>
}

/**
 * Safely extract one simulation's result from a raw `result_summary` object
 * that is in the TROEF format (`{ [simId]: { kpis, series, hidden_fields } }`).
 *
 * Returns `null` when the summary is missing, uses the wrong format, or the
 * requested `simulationId` is absent.
 */
export function extractTroefSimResult(
  resultSummary: unknown,
  simulationId: string,
): TroefSimResult | null {
  if (
    resultSummary == null ||
    typeof resultSummary !== 'object' ||
    // Guard against the legacy `by_simulation_id` shape
    'by_simulation_id' in (resultSummary as object)
  ) {
    return null
  }

  const map = resultSummary as Record<string, unknown>
  const entry = map[simulationId]
  if (entry == null || typeof entry !== 'object') return null

  const typed = entry as Partial<TroefSimResult>
  if (!typed.kpis || !typed.series) return null

  return typed as TroefSimResult
}

export function toggleChartModes(current: string[], toggled: ChartMode): string[] {
  const individualModes = CHART_MODE_OPTIONS.filter((mode) => mode !== 'Combined')

  if (toggled === 'Combined') {
    return current.includes('Combined') ? [] : [...CHART_MODE_OPTIONS]
  }

  const currentWithoutCombined = current.filter((mode) => mode !== 'Combined')
  const nextWithoutCombined = currentWithoutCombined.includes(toggled)
    ? currentWithoutCombined.filter((mode) => mode !== toggled)
    : [...currentWithoutCombined, toggled]

  const hasAllIndividualModes = individualModes.every((mode) =>
    nextWithoutCombined.includes(mode),
  )

  return hasAllIndividualModes
    ? [...CHART_MODE_OPTIONS]
    : individualModes.filter((mode) => nextWithoutCombined.includes(mode))
}

export function buildChartLegendSelection(visibleModes: string[]): ChartLegendSelection {
  const showAll = visibleModes.includes('Combined')
  const showPv = showAll || visibleModes.includes('PV Demand P_Exchange')
  const showBattery = showAll || visibleModes.includes('Battery Charge/Discharge')
  const showSoc = showAll || visibleModes.includes('SoC')

  return {
    'PV Generation': showPv,
    'Base Load': showPv,
    'Power Exchange': showPv,
    'Battery Charge': showBattery,
    'Battery Discharge': showBattery,
    SoC: showSoc,
  }
}

export function readDataZoomWindow(event: unknown): ChartZoomWindow | null {
  const pickWindow = (value: unknown): ChartZoomWindow | null => {
    if (!value || typeof value !== 'object') return null

    const maybeWindow = value as { start?: unknown; end?: unknown }
    if (typeof maybeWindow.start === 'number' && typeof maybeWindow.end === 'number') {
      return { start: maybeWindow.start, end: maybeWindow.end }
    }

    return null
  }

  const direct = pickWindow(event)
  if (direct) return direct

  if (!event || typeof event !== 'object') return null
  const batch = (event as { batch?: unknown }).batch
  if (!Array.isArray(batch) || batch.length === 0) return null

  return pickWindow(batch[0])
}
