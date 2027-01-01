/**
 * Pure helper utilities for the Visualization page.
 * Kept in a separate module so they can be unit-tested without rendering React.
 */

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

/**
 * Hourly series of one simulation in EnvironmentRun.result_summary. This is stored JSON, so a run can lack
 * any of them.
 */
export interface TroefSeries {
  demand?: number[]
  pv?: number[]
  grid_import?: number[]
  grid_export?: number[]
  battery_charge?: number[]
  battery_discharge?: number[]
  soc?: number[]
  net_load?: number[]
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

function isRecord(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === 'object' && !Array.isArray(value)
}

/** Compute average of finite numeric entries in a slice; returns 0 for missing or empty inputs. */
function sliceAvg(arr: readonly number[] | null | undefined, start: number, end: number): number {
  if (!Array.isArray(arr) || arr.length === 0 || end <= start) return 0
  const from = Math.max(0, start)
  const to = Math.min(end, arr.length)
  if (to <= from) return 0

  let sum = 0
  let count = 0
  for (let i = from; i < to; i++) {
    const value = arr[i]
    if (typeof value === 'number' && Number.isFinite(value)) {
      sum += value
      count += 1
    }
  }

  if (count === 0) return 0
  const avg = sum / count
  if (!Number.isFinite(avg) || avg === 0) return 0
  return avg
}

/**
 * Aggregate 8 760-element hourly arrays into 12 monthly `MonthlyChartDatum` objects.
 *
 * Shorter arrays (e.g. preview data) are handled gracefully — missing hours are
 * treated as 0 by the slice/avg logic.
 */
export function hourlyToMonthlyChartData(series: TroefSeries | null | undefined): MonthlyChartDatum[] {
  let offset = 0
  return VIZ_MONTHS.map((month, i) => {
    const hours = MONTH_HOURS[i]
    const start = offset
    const end = offset + hours
    offset = end

    const avgBatteryDischarge = sliceAvg(series?.battery_discharge, start, end)
    const rawPowerExchange =
      sliceAvg(series?.grid_import, start, end) - sliceAvg(series?.grid_export, start, end)

    return {
      month,
      pvGeneration: sliceAvg(series?.pv, start, end),
      baseLoad: sliceAvg(series?.demand, start, end),
      powerExchange: rawPowerExchange === 0 ? 0 : rawPowerExchange,
      batteryCharge: sliceAvg(series?.battery_charge, start, end),
      batteryDischarge: avgBatteryDischarge === 0 ? 0 : -avgBatteryDischarge,
      soc: sliceAvg(series?.soc, start, end),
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

/** Where one input profile of a run came from; `file` is the name of the uploaded or sample file. */
interface TroefRunInput {
  source: 'upload' | 'sample' | 'building' | 'none'
  file?: string
}

/** Full per-simulation result block from a TROEF run. */
export interface TroefSimResult {
  kpis: TroefKpis
  series: TroefSeries
  hidden_fields: Record<string, unknown>
  /** Absent on runs stored before the backend recorded it. */
  inputs?: { demand: TroefRunInput; pv: TroefRunInput }
  /** SoC (0–1) a rule-based run started the year with; see `batteryWasResetDaily`. */
  soc_start?: number
}

/** Community (LEC) results carry the series of every building next to the totals. */
export function isCommunityResult(result: TroefSimResult): boolean {
  return Object.hasOwn(result, 'lec_series')
}

export const BATTERY_RESET_EXPLANATION =
  'An older calculation put the battery back to a fixed charge every day, so costs and KPIs can look better than they are. Run the experiment again for correct results.'

/**
 * Whether a stored result comes from the older rule-based calculation, which put the battery back to a fixed
 * charge every midnight. Results that carry the charge over have `soc_start`; AI dispatch and community runs
 * never reset it, and without any battery flow the reset changed nothing.
 */
export function batteryWasResetDaily(result: TroefSimResult): boolean {
  if (
    typeof result.soc_start === 'number' ||
    result.hidden_fields?.algorithm === 'ai_dispatch' ||
    isCommunityResult(result)
  ) {
    return false
  }
  return [result.series.battery_charge, result.series.battery_discharge].some(
    (flow) => Array.isArray(flow) && flow.some((kw) => kw > 0),
  )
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
    !isRecord(resultSummary) ||
    // Guard against the legacy `by_simulation_id` shape
    Object.hasOwn(resultSummary, 'by_simulation_id') ||
    !Object.hasOwn(resultSummary, simulationId)
  ) {
    return null
  }

  const entry = resultSummary[simulationId]
  if (!isRecord(entry)) return null

  const kpis = Object.hasOwn(entry, 'kpis') ? entry.kpis : null
  const series = Object.hasOwn(entry, 'series') ? entry.series : null
  if (!isRecord(kpis) || !isRecord(series)) return null

  const result = entry as unknown as TroefSimResult
  // Older community runs stored SoC as 0–100 and no unit; every reader expects a fraction.
  if (isCommunityResult(result) && result.hidden_fields?.soc_unit !== 'fraction' && Array.isArray(result.series.soc)) {
    return { ...result, series: { ...result.series, soc: result.series.soc.map((percent) => percent / 100) } }
  }
  return result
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
    if (!isRecord(value)) return null

    const start = Object.hasOwn(value, 'start') ? value.start : undefined
    const end = Object.hasOwn(value, 'end') ? value.end : undefined
    if (
      typeof start === 'number' &&
      Number.isFinite(start) &&
      typeof end === 'number' &&
      Number.isFinite(end)
    ) {
      return { start, end }
    }

    return null
  }

  const direct = pickWindow(event)
  if (direct) return direct

  if (!isRecord(event)) return null
  const batch = Object.hasOwn(event, 'batch') ? event.batch : undefined
  if (!Array.isArray(batch) || batch.length === 0) return null

  return pickWindow(batch[0])
}
