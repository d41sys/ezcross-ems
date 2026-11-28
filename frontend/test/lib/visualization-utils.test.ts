import { describe, it, expect } from 'vitest'

import {
  buildChartLegendSelection,
  CHART_MODE_OPTIONS,
  hourlyToMonthlyChartData,
  extractTroefSimResult,
  MONTH_HOURS,
  readDataZoomWindow,
  toggleChartModes,
  VIZ_MONTHS,
  type TroefSeries,
  type TroefSimResult,
} from '@/lib/visualization-utils'

// ── Helpers ──────────────────────────────────────────────────────────────────

/** Create a flat array of `length` filled with `value`. */
function fill(length: number, value: number): number[] {
  return Array<number>(length).fill(value)
}

/** Build a full 8 760-element TroefSeries with all channels set to a constant. */
function uniformSeries(value: number): TroefSeries {
  return {
    demand: fill(8760, value),
    pv: fill(8760, value),
    grid_import: fill(8760, value),
    grid_export: fill(8760, value),
    battery_charge: fill(8760, value),
    battery_discharge: fill(8760, value),
    soc: fill(8760, value),
    net_load: fill(8760, value),
  }
}

/** Build an empty TroefSeries (all channels are zero-length arrays). */
function emptySeries(): TroefSeries {
  return {
    demand: [],
    pv: [],
    grid_import: [],
    grid_export: [],
    battery_charge: [],
    battery_discharge: [],
    soc: [],
    net_load: [],
  }
}

// ── hourlyToMonthlyChartData ─────────────────────────────────────────────────

describe('hourlyToMonthlyChartData', () => {
  it('returns exactly 12 monthly data points', () => {
    const result = hourlyToMonthlyChartData(uniformSeries(1))
    expect(result).toHaveLength(12)
  })

  it('month labels match VIZ_MONTHS in order', () => {
    const result = hourlyToMonthlyChartData(uniformSeries(0))
    expect(result.map((d) => d.month)).toEqual([...VIZ_MONTHS])
  })

  it('produces the correct average when all hourly values are equal', () => {
    const result = hourlyToMonthlyChartData(uniformSeries(3))

    for (const datum of result) {
      expect(datum.pvGeneration).toBeCloseTo(3)
      expect(datum.baseLoad).toBeCloseTo(3)
      expect(datum.batteryCharge).toBeCloseTo(3)
      expect(datum.batteryDischarge).toBeCloseTo(-3)
      expect(datum.soc).toBeCloseTo(3)
      // powerExchange = grid_import − grid_export = 3 − 3 = 0
      expect(datum.powerExchange).toBeCloseTo(0)
    }
  })

  it('aggregates January (first 744 h) separately from other months', () => {
    const series = emptySeries()
    // January = indices 0..743 → value 10; all remaining hours → 0
    series.pv = [...fill(744, 10), ...fill(8760 - 744, 0)]
    series.demand = fill(8760, 0)
    series.grid_import = fill(8760, 0)
    series.grid_export = fill(8760, 0)
    series.battery_charge = fill(8760, 0)
    series.battery_discharge = fill(8760, 0)
    series.soc = fill(8760, 0)
    series.net_load = fill(8760, 0)

    const result = hourlyToMonthlyChartData(series)

    expect(result[0].month).toBe('Jan')
    expect(result[0].pvGeneration).toBeCloseTo(10)

    for (const datum of result.slice(1)) {
      expect(datum.pvGeneration).toBeCloseTo(0)
    }
  })

  it('uses MONTH_HOURS boundaries so each month covers the correct slice', () => {
    // Give each month a unique value equal to its 1-based index.
    const series = emptySeries()
    series.pv = []
    MONTH_HOURS.forEach((hours, i) => {
      series.pv.push(...fill(hours, i + 1))
    })
    // Fill other channels with zeros so they don't pollute assertions.
    const zeros = fill(8760, 0)
    series.demand = zeros
    series.grid_import = zeros
    series.grid_export = zeros
    series.battery_charge = zeros
    series.battery_discharge = zeros
    series.soc = zeros
    series.net_load = zeros

    const result = hourlyToMonthlyChartData(series)

    result.forEach((datum, i) => {
      expect(datum.pvGeneration).toBeCloseTo(i + 1, 5)
    })
  })

  it('powerExchange equals grid_import average minus grid_export average', () => {
    const series = uniformSeries(0)
    series.grid_import = fill(8760, 4)
    series.grid_export = fill(8760, 1.5)

    const result = hourlyToMonthlyChartData(series)

    for (const datum of result) {
      expect(datum.powerExchange).toBeCloseTo(2.5)
    }
  })

  it('handles empty series arrays gracefully (returns 0 for every value)', () => {
    const result = hourlyToMonthlyChartData(emptySeries())

    expect(result).toHaveLength(12)
    for (const datum of result) {
      expect(datum.pvGeneration).toBe(0)
      expect(datum.baseLoad).toBe(0)
      expect(datum.powerExchange).toBe(0)
      expect(datum.batteryCharge).toBe(0)
      expect(datum.batteryDischarge).toBe(0)
      expect(datum.soc).toBe(0)
    }
  })

  it('handles arrays shorter than 8 760 without throwing', () => {
    // Only provide enough data for the first two months (744 + 672 = 1416 h).
    const short: TroefSeries = {
      demand: fill(1416, 5),
      pv: fill(1416, 2),
      grid_import: fill(1416, 1),
      grid_export: fill(1416, 0),
      battery_charge: fill(1416, 0),
      battery_discharge: fill(1416, 0),
      soc: fill(1416, 50),
      net_load: fill(1416, 0),
    }

    expect(() => hourlyToMonthlyChartData(short)).not.toThrow()

    const result = hourlyToMonthlyChartData(short)
    // Jan should have the full average; months beyond the data should be 0.
    expect(result[0].pvGeneration).toBeCloseTo(2)
    expect(result[11].pvGeneration).toBe(0) // Dec is all zeros
  })
})

// ── extractTroefSimResult ────────────────────────────────────────────────────

const VALID_KPIS = { sc: 0.8, ss: 0.7, bess: 0.5, fp: 100, cap: 200, cost: 1000 }
const VALID_SERIES: TroefSeries = {
  demand: [1, 2, 3],
  pv: [4, 5, 6],
  grid_import: [0.1, 0.2],
  grid_export: [0.05],
  battery_charge: [0.3],
  battery_discharge: [0.4],
  soc: [50, 60],
  net_load: [0.5],
}

const VALID_SUMMARY = {
  'sim-1': {
    kpis: VALID_KPIS,
    series: VALID_SERIES,
    hidden_fields: { extra: true },
  },
}

describe('extractTroefSimResult', () => {
  it('returns null when resultSummary is null', () => {
    expect(extractTroefSimResult(null, 'sim-1')).toBeNull()
  })

  it('returns null when resultSummary is undefined', () => {
    expect(extractTroefSimResult(undefined, 'sim-1')).toBeNull()
  })

  it('returns null for a string input', () => {
    expect(extractTroefSimResult('not-an-object', 'sim-1')).toBeNull()
  })

  it('returns null for a number input', () => {
    expect(extractTroefSimResult(42, 'sim-1')).toBeNull()
  })

  it('returns null for the legacy by_simulation_id shape', () => {
    const legacy = { by_simulation_id: { 'sim-1': { SC: 0.8 } } }
    expect(extractTroefSimResult(legacy, 'sim-1')).toBeNull()
  })

  it('returns null when the requested simulationId is absent', () => {
    expect(extractTroefSimResult(VALID_SUMMARY, 'sim-999')).toBeNull()
  })

  it('returns null when the entry has no kpis', () => {
    const noKpis = { 'sim-1': { series: VALID_SERIES, hidden_fields: {} } }
    expect(extractTroefSimResult(noKpis, 'sim-1')).toBeNull()
  })

  it('returns null when the entry has no series', () => {
    const noSeries = { 'sim-1': { kpis: VALID_KPIS, hidden_fields: {} } }
    expect(extractTroefSimResult(noSeries, 'sim-1')).toBeNull()
  })

  it('returns null when the entry value is a primitive', () => {
    expect(extractTroefSimResult({ 'sim-1': 42 }, 'sim-1')).toBeNull()
  })

  it('returns null when the entry value is null', () => {
    expect(extractTroefSimResult({ 'sim-1': null }, 'sim-1')).toBeNull()
  })

  it('returns the TroefSimResult with correct kpis for a valid input', () => {
    const result = extractTroefSimResult(VALID_SUMMARY, 'sim-1') as TroefSimResult

    expect(result).not.toBeNull()
    expect(result.kpis.sc).toBe(0.8)
    expect(result.kpis.ss).toBe(0.7)
    expect(result.kpis.bess).toBe(0.5)
    expect(result.kpis.fp).toBe(100)
    expect(result.kpis.cap).toBe(200)
    expect(result.kpis.cost).toBe(1000)
  })

  it('returns the TroefSimResult with the correct series reference', () => {
    const result = extractTroefSimResult(VALID_SUMMARY, 'sim-1') as TroefSimResult

    expect(result.series.pv).toEqual([4, 5, 6])
    expect(result.series.demand).toEqual([1, 2, 3])
  })

  it('returns the correct entry when multiple simulation ids exist', () => {
    const multiSummary = {
      'sim-A': { kpis: { sc: 0.1, ss: 0.1, bess: 0, fp: 0, cap: 0, cost: 0 }, series: VALID_SERIES, hidden_fields: {} },
      'sim-B': { kpis: { sc: 0.9, ss: 0.9, bess: 1, fp: 50, cap: 100, cost: 500 }, series: VALID_SERIES, hidden_fields: {} },
    }

    const resultA = extractTroefSimResult(multiSummary, 'sim-A') as TroefSimResult
    const resultB = extractTroefSimResult(multiSummary, 'sim-B') as TroefSimResult

    expect(resultA.kpis.sc).toBe(0.1)
    expect(resultB.kpis.sc).toBe(0.9)
  })

  it('returns null for an empty summary object when the id is not present', () => {
    expect(extractTroefSimResult({}, 'sim-1')).toBeNull()
  })
})

describe('toggleChartModes', () => {
  it('turns Combined on as an all-series view', () => {
    expect(toggleChartModes([], 'Combined')).toEqual([...CHART_MODE_OPTIONS])
  })

  it('turns Combined off by clearing all chart modes', () => {
    expect(toggleChartModes([...CHART_MODE_OPTIONS], 'Combined')).toEqual([])
  })

  it('adds a non-combined option without clearing existing selections', () => {
    expect(toggleChartModes(['PV Demand P_Exchange'], 'Battery Charge/Discharge')).toEqual([
      'PV Demand P_Exchange',
      'Battery Charge/Discharge',
    ])
  })

  it('removes a selected non-combined option when clicking it again', () => {
    expect(toggleChartModes(['PV Demand P_Exchange', 'SoC'], 'SoC')).toEqual([
      'PV Demand P_Exchange',
    ])
  })

  it('keeps other selections when removing one option from Combined', () => {
    expect(toggleChartModes([...CHART_MODE_OPTIONS], 'Battery Charge/Discharge')).toEqual([
      'PV Demand P_Exchange',
      'SoC',
    ])
  })

  it('promotes the selection to Combined when all individual modes are selected', () => {
    expect(
      toggleChartModes(['PV Demand P_Exchange', 'Battery Charge/Discharge'], 'SoC'),
    ).toEqual([...CHART_MODE_OPTIONS])
  })
})

describe('readDataZoomWindow', () => {
  it('reads start and end from a direct event payload', () => {
    expect(readDataZoomWindow({ start: 12, end: 48 })).toEqual({ start: 12, end: 48 })
  })

  it('reads start and end from the first batch item', () => {
    expect(readDataZoomWindow({ batch: [{ start: 20, end: 80 }] })).toEqual({ start: 20, end: 80 })
  })

  it('returns null when the payload does not contain a usable zoom range', () => {
    expect(readDataZoomWindow({ batch: [{}] })).toBeNull()
    expect(readDataZoomWindow({})).toBeNull()
    expect(readDataZoomWindow(null)).toBeNull()
  })
})

describe('buildChartLegendSelection', () => {
  it('selects all chart series when Combined is active', () => {
    expect(buildChartLegendSelection([...CHART_MODE_OPTIONS])).toEqual({
      'PV Generation': true,
      'Base Load': true,
      'Power Exchange': true,
      'Battery Charge': true,
      'Battery Discharge': true,
      SoC: true,
    })
  })

  it('keeps PV-related traces together under the PV filter', () => {
    expect(buildChartLegendSelection(['PV Demand P_Exchange'])).toEqual({
      'PV Generation': true,
      'Base Load': true,
      'Power Exchange': true,
      'Battery Charge': false,
      'Battery Discharge': false,
      SoC: false,
    })
  })

  it('supports mixed multi-select visibility without replacing the series set', () => {
    expect(buildChartLegendSelection(['Battery Charge/Discharge', 'SoC'])).toEqual({
      'PV Generation': false,
      'Base Load': false,
      'Power Exchange': false,
      'Battery Charge': true,
      'Battery Discharge': true,
      SoC: true,
    })
  })
})
