import { afterEach, describe, expect, it, vi } from 'vitest'

import type { EnvironmentRun } from '@/lib/api'
import { buildApiUrl, getServerApiBaseUrl } from '@/lib/api-url'
import {
  formatCurrency,
  formatDate,
  formatDateTime,
  formatDuration,
  formatEnergy,
  formatNumber,
  formatPercent,
  formatPower,
  formatRelativeTime,
  formatTime,
} from '@/lib/formatters'
import {
  DEFAULT_SIMULATION_YEAR,
  extractHourlyRun,
  hourlyLabels,
} from '@/lib/simulation-hourly'
import {
  extractTroefSimResult,
  hourlyToMonthlyChartData,
  readDataZoomWindow,
  type TroefSeries,
  type TroefSimResult,
} from '@/lib/visualization-utils'

// ── formatters.ts ────────────────────────────────────────────────────────────

describe('formatters hardening', () => {
  it('returns em-dash for Infinity, -Infinity, and NaN across all numeric formatters', () => {
    const nonFinite = [Infinity, -Infinity, NaN]

    for (const value of nonFinite) {
      expect(formatDuration(value)).toBe('—')
      expect(formatNumber(value)).toBe('—')
      expect(formatNumber(value, 2)).toBe('—')
      expect(formatPower(value)).toBe('—')
      expect(formatEnergy(value)).toBe('—')
      expect(formatPercent(value)).toBe('—')
      expect(formatPercent(value, 1)).toBe('—')
      expect(formatCurrency(value)).toBe('—')
    }
  })

  it('normalizes -0 and values rounding to -0 so negative zero is never printed', () => {
    expect(formatNumber(-0)).toBe('0')
    expect(formatNumber(-0, 1)).toBe('0.0')
    expect(formatNumber(-0.001, 1)).toBe('0.0')
    expect(formatNumber(-0.0001)).toBe('0')
    expect(formatPower(-0)).toBe('0 kW')
    expect(formatPower(-0.0001)).toBe('0 W')
    expect(formatEnergy(-0)).toBe('0 kWh')
    expect(formatEnergy(-0.01)).toBe('0.0 kWh')
    expect(formatPercent(-0)).toBe('0%')
    expect(formatPercent(-0, 1)).toBe('0.0%')
    expect(formatPercent(-0.01, 1)).toBe('0.0%')
    expect(formatCurrency(-0)).toBe('€0.00')
    expect(formatCurrency(-0.001)).toBe('€0.00')
    expect(formatCurrency(-0, 'INVALID')).toBe('0.00 INVALID')
    expect(formatDuration(-0)).toBe('0s')
  })

  it('safely clamps and validates digits in formatNumber and formatPercent without throwing RangeError', () => {
    expect(() => formatNumber(12.345, -3)).not.toThrow()
    expect(formatNumber(12.345, -3)).toBe('12')

    expect(() => formatNumber(12.345, 25)).not.toThrow()
    expect(formatNumber(12.5, 25)).toBe('12.50000000000000000000')

    expect(() => formatNumber(12.345, 1.9)).not.toThrow()
    expect(formatNumber(12.345, 1.9)).toBe('12.3')

    expect(formatNumber(12.345, NaN)).toBe('12.345')
    expect(formatNumber(12.345, Infinity)).toBe('12.345')
    expect(formatNumber(12.345, -Infinity)).toBe('12.345')

    expect(() => formatPercent(42.567, -2)).not.toThrow()
    expect(formatPercent(42.567, -2)).toBe('43%')

    expect(() => formatPercent(42.5, 30)).not.toThrow()
    expect(formatPercent(42.5, 30)).toBe('42.50000000000000000000%')

    expect(formatPercent(42.567, 1.9)).toBe('42.6%')
    expect(formatPercent(42.567, NaN)).toBe('43%')
    expect(formatPercent(42.567, Infinity)).toBe('43%')
  })

  it('guards formatRelativeTime against invalid Date or non-finite now values', () => {
    const validDate = new Date('2026-09-26T12:00:00Z')

    expect(formatRelativeTime(validDate, new Date('invalid'))).toBe('—')
    expect(formatRelativeTime(validDate, NaN)).toBe('—')
    expect(formatRelativeTime(validDate, Infinity)).toBe('—')
    expect(formatRelativeTime(validDate, -Infinity)).toBe('—')
  })

  it('transitions formatPower cleanly across the W to kW rounding boundary', () => {
    expect(formatPower(0.9994)).toBe('999 W')
    expect(formatPower(0.9995)).toBe('1.0 kW')
    expect(formatPower(0.9999)).toBe('1.0 kW')
    expect(formatPower(-0.9994)).toBe('-999 W')
    expect(formatPower(-0.9995)).toBe('-1.0 kW')
    expect(formatPower(-0.9999)).toBe('-1.0 kW')
    expect(formatPower(-0.5)).toBe('-500 W')
  })

  it('rejects non-finite numeric timestamps and blank strings in date/time formatters', () => {
    const invalidInputs = [Infinity, -Infinity, NaN, '', '   ', '\t\n', new Date(NaN), 1e20]

    for (const input of invalidInputs) {
      expect(formatDate(input)).toBe('—')
      expect(formatDateTime(input)).toBe('—')
      expect(formatTime(input)).toBe('—')
      expect(formatRelativeTime(input, Date.now())).toBe('—')
    }
  })
})

// ── api-url.ts ───────────────────────────────────────────────────────────────

describe('api-url hardening', () => {
  afterEach(() => {
    vi.unstubAllEnvs()
  })

  it('trims API_URL and falls back to default when empty or whitespace-only', () => {
    vi.stubEnv('API_URL', '')
    expect(getServerApiBaseUrl()).toBe('http://localhost:8000')

    vi.stubEnv('API_URL', '   \t\n  ')
    expect(getServerApiBaseUrl()).toBe('http://localhost:8000')

    vi.stubEnv('API_URL', '  http://backend.internal:9000  ')
    expect(getServerApiBaseUrl()).toBe('http://backend.internal:9000')
  })

  it('strips trailing slashes and /api/v1 suffixes from baseUrl', () => {
    expect(buildApiUrl('/health', 'http://host/api/v1/')).toBe('http://host/api/v1/health')
    expect(buildApiUrl('/health', '  http://host/api/v1//api/v1///  ')).toBe(
      'http://host/api/v1/health',
    )
    expect(buildApiUrl('/health', 'http://host///')).toBe('http://host/api/v1/health')
    expect(buildApiUrl('/health', '   ')).toBe('/api/v1/health')
    expect(buildApiUrl('/health', 'http://host/api/v10/')).toBe(
      'http://host/api/v10/api/v1/health',
    )
  })

  it('trims path and strips /api/v1 prefixes before query strings and fragments', () => {
    expect(buildApiUrl('/api/v1?x=1')).toBe('/api/v1?x=1')
    expect(buildApiUrl('/api/v1#section')).toBe('/api/v1#section')
    expect(buildApiUrl('  /api/v1?a=1&b=2  ', 'http://host/api/v1/')).toBe(
      'http://host/api/v1?a=1&b=2',
    )
    expect(buildApiUrl('  api/v1#top  ', 'http://host')).toBe('http://host/api/v1#top')
    expect(buildApiUrl('  /auth/login  ', 'http://host')).toBe('http://host/api/v1/auth/login')
    expect(buildApiUrl('  auth/login  ')).toBe('/api/v1/auth/login')
    expect(buildApiUrl('/api/v1/api/v1?x=1')).toBe('/api/v1?x=1')
    expect(buildApiUrl('/api/v10/items')).toBe('/api/v1/api/v10/items')
    expect(buildApiUrl('   ')).toBe('/api/v1')
  })
})

// ── simulation-hourly.ts ─────────────────────────────────────────────────────

const SAMPLE_SERIES: TroefSeries = {
  demand: [10, 12],
  pv: [0, 3],
  grid_import: [10, 9],
  grid_export: [0, 0],
  battery_charge: [0, 0],
  battery_discharge: [0, 0],
  soc: [0.5, 0.5],
  net_load: [10, 9],
}

function makeRun(
  resultOverride: Record<string, unknown> = {},
  simulationRows?: unknown[],
): EnvironmentRun {
  return {
    id: 1,
    environment_id: 7,
    status: 'COMPLETED',
    algorithm: 'troef_milp',
    selected_simulation_ids: ['sim-1'],
    input_metadata_snapshot: simulationRows ? { simulation_rows: simulationRows } : {},
    result_summary: {
      'sim-1': {
        kpis: { sc: 0.7, ss: 0.4, bess: 0.5, fp: 0.2, cap: 0, cost: 1000 },
        series: SAMPLE_SERIES,
        hidden_fields: {},
        ...resultOverride,
      },
    } as EnvironmentRun['result_summary'],
    error_message: null,
    celery_task_id: null,
    started_at: null,
    completed_at: null,
    created_at: '2026-09-18T14:10:00Z',
    updated_at: '2026-09-18T14:10:00Z',
  }
}

describe('simulation-hourly hardening', () => {
  it('guards hourlyLabels against non-finite, negative, or fractional hours and invalid years', () => {
    expect(hourlyLabels(2025, 0)).toEqual([])
    expect(hourlyLabels(2025, -5)).toEqual([])
    expect(hourlyLabels(2025, NaN)).toEqual([])
    expect(hourlyLabels(2025, Infinity)).toEqual([])
    expect(hourlyLabels(2025, -Infinity)).toEqual([])
    expect(hourlyLabels(2025, 0.9)).toEqual([])
    expect(hourlyLabels(2025, 3.9)).toEqual(['Jan 01 00:00', 'Jan 01 01:00', 'Jan 01 02:00'])

    const defaultLabels = hourlyLabels(DEFAULT_SIMULATION_YEAR, 24)
    expect(hourlyLabels(NaN, 24)).toEqual(defaultLabels)
    expect(hourlyLabels(Infinity, 24)).toEqual(defaultLabels)
    expect(hourlyLabels(-Infinity, 24)).toEqual(defaultLabels)
    expect(hourlyLabels(1e9, 24)).toEqual(defaultLabels)

    // Fractional leap year truncates to 2024
    const leapLabels = hourlyLabels(2024.9, 60 * 24)
    expect(leapLabels[59 * 24]).toBe('Feb 29 00:00')
  })

  it('ignores inherited prototype properties on simulation rows via Object.hasOwn', () => {
    const inherited = Object.create({
      id: 'sim-1',
      year: 1999,
      socMin: 15,
      socMax: 85,
      batteryScale: 2,
      batteryCapacity: 500,
      powerContract: 100,
    }) as Record<string, unknown>

    const extracted = extractHourlyRun(makeRun(), 'sim-1', inherited)
    expect(extracted?.config).toEqual({
      year: DEFAULT_SIMULATION_YEAR,
      batteryCapacityKwh: 0,
      gridLimitKw: null,
      socMinPct: null,
      socMaxPct: null,
      socUnit: 'fraction',
    })
  })

  it('guards batteryCapacityKwh so it is always finite and non-negative', () => {
    // Non-finite KPI cap falls back to valid row scale * capacity
    const infCapRun = makeRun(
      { kpis: { sc: 0, ss: 0, bess: 0, fp: 0, cap: Infinity, cost: 0 } },
      [{ id: 'sim-1', batteryScale: '2', batteryCapacity: '150' }],
    )
    expect(extractHourlyRun(infCapRun, 'sim-1')?.config.batteryCapacityKwh).toBe(300)

    // Negative KPI cap and negative row scale/capacity produce 0
    const negCapRun = makeRun(
      { kpis: { sc: 0, ss: 0, bess: 0, fp: 0, cap: -50, cost: 0 } },
      [{ id: 'sim-1', batteryScale: '-1', batteryCapacity: '200' }],
    )
    expect(extractHourlyRun(negCapRun, 'sim-1')?.config.batteryCapacityKwh).toBe(0)

    // Two negatives must not multiply to positive capacity
    const doubleNegRun = makeRun({}, [
      { id: 'sim-1', batteryScale: -2, batteryCapacity: -100 },
    ])
    expect(extractHourlyRun(doubleNegRun, 'sim-1')?.config.batteryCapacityKwh).toBe(0)

    // Overflowing scale * capacity falls back to 0
    const overflowRun = makeRun({}, [
      { id: 'sim-1', batteryScale: 1e308, batteryCapacity: 10 },
    ])
    expect(extractHourlyRun(overflowRun, 'sim-1')?.config.batteryCapacityKwh).toBe(0)
  })

  it('validates socMinPct and socMaxPct to finite percentages in [0, 100]', () => {
    const invalidSoc = extractHourlyRun(makeRun(), 'sim-1', {
      id: 'sim-1',
      socMin: -10,
      socMax: 150,
    })
    expect(invalidSoc?.config.socMinPct).toBeNull()
    expect(invalidSoc?.config.socMaxPct).toBeNull()

    const negFraction = extractHourlyRun(makeRun(), 'sim-1', {
      id: 'sim-1',
      socMin: -0.2,
      socMax: 'Infinity',
    })
    expect(negFraction?.config.socMinPct).toBeNull()
    expect(negFraction?.config.socMaxPct).toBeNull()

    const boundaries = extractHourlyRun(makeRun(), 'sim-1', {
      id: 'sim-1',
      socMin: -0,
      socMax: 1,
    })
    expect(Object.is(boundaries?.config.socMinPct, 0)).toBe(true)
    expect(boundaries?.config.socMaxPct).toBe(100)

    const fullHundred = extractHourlyRun(makeRun(), 'sim-1', {
      id: 'sim-1',
      socMin: 0,
      socMax: 100,
    })
    expect(fullHundred?.config.socMinPct).toBe(0)
    expect(fullHundred?.config.socMaxPct).toBe(100)
  })

  it('returns null when series.demand is not an array and tolerates malformed snapshot rows', () => {
    const badDemandRun = makeRun({
      series: { ...SAMPLE_SERIES, demand: 'not-an-array' },
    })
    expect(extractHourlyRun(badDemandRun, 'sim-1')).toBeNull()

    const noisySnapshotRun = makeRun({}, [
      null,
      'bad',
      ['array'],
      { id: 'sim-1', year: 2026 },
    ])
    expect(extractHourlyRun(noisySnapshotRun, 'sim-1')?.config.year).toBe(2026)
  })
})

// ── visualization-utils.ts ───────────────────────────────────────────────────

const VALID_KPIS = { sc: 0.8, ss: 0.7, bess: 0.5, fp: 100, cap: 200, cost: 1000 }

describe('visualization-utils hardening', () => {
  it('blocks arrays and Object.prototype keys in extractTroefSimResult', () => {
    const validEntry: TroefSimResult = {
      kpis: VALID_KPIS,
      series: SAMPLE_SERIES,
      hidden_fields: {},
    }

    // Array summary rejected even when index '0' holds a valid entry
    expect(extractTroefSimResult([validEntry], '0')).toBeNull()

    // Inherited prototype keys rejected
    const summary = { 'sim-1': validEntry }
    expect(extractTroefSimResult(summary, 'toString')).toBeNull()
    expect(extractTroefSimResult(summary, '__proto__')).toBeNull()
    expect(extractTroefSimResult(summary, 'constructor')).toBeNull()
    expect(extractTroefSimResult(summary, 'valueOf')).toBeNull()
    expect(extractTroefSimResult(summary, 'hasOwnProperty')).toBeNull()

    // Null-prototype map works cleanly
    const nullProto = Object.assign(Object.create(null) as Record<string, unknown>, {
      'sim-1': validEntry,
    })
    expect(extractTroefSimResult(nullProto, 'sim-1')).toBe(validEntry)
  })

  it('rejects non-plain-object entries, kpis, and series in extractTroefSimResult', () => {
    expect(extractTroefSimResult({ 'sim-1': [1, 2, 3] }, 'sim-1')).toBeNull()
    expect(
      extractTroefSimResult({ 'sim-1': { kpis: [1], series: SAMPLE_SERIES } }, 'sim-1'),
    ).toBeNull()
    expect(
      extractTroefSimResult({ 'sim-1': { kpis: 'bad', series: SAMPLE_SERIES } }, 'sim-1'),
    ).toBeNull()
    expect(
      extractTroefSimResult({ 'sim-1': { kpis: VALID_KPIS, series: [1, 2] } }, 'sim-1'),
    ).toBeNull()
    expect(
      extractTroefSimResult({ 'sim-1': { kpis: VALID_KPIS, series: 'bad' } }, 'sim-1'),
    ).toBeNull()

    // Inherited kpis/series rejected
    const inheritedEntry = Object.create({ kpis: VALID_KPIS, series: SAMPLE_SERIES })
    expect(extractTroefSimResult({ 'sim-1': inheritedEntry }, 'sim-1')).toBeNull()
  })

  it('ignores NaN and Infinity samples, normalizes -0, and handles missing arrays in hourlyToMonthlyChartData', () => {
    const dirtySeries: Partial<TroefSeries> = {
      pv: [10, NaN, 20, Infinity, -Infinity],
      demand: [NaN, Infinity, -Infinity],
      grid_import: [-0, -0],
      grid_export: [-0, -0],
      battery_charge: [-0, 0],
      battery_discharge: [-0, NaN],
      // soc intentionally omitted to test missing series field
    }

    const monthly = hourlyToMonthlyChartData(dirtySeries)
    expect(monthly).toHaveLength(12)

    const jan = monthly[0]
    expect(jan.pvGeneration).toBeCloseTo(15)
    expect(jan.baseLoad).toBe(0)
    expect(Object.is(jan.powerExchange, 0)).toBe(true)
    expect(Object.is(jan.batteryCharge, 0)).toBe(true)
    expect(Object.is(jan.batteryDischarge, 0)).toBe(true)
    expect(Object.is(jan.soc, 0)).toBe(true)

    // Non-array runtime fields do not throw
    const malformed = {
      pv: 'bad',
      demand: null,
      grid_import: 123,
    } as unknown as TroefSeries
    expect(() => hourlyToMonthlyChartData(malformed)).not.toThrow()
    expect(hourlyToMonthlyChartData(malformed)[0].pvGeneration).toBe(0)
  })

  it('rejects non-finite zoom bounds and array payloads in readDataZoomWindow', () => {
    expect(readDataZoomWindow({ start: NaN, end: 50 })).toBeNull()
    expect(readDataZoomWindow({ start: 0, end: Infinity })).toBeNull()
    expect(readDataZoomWindow({ batch: [{ start: -Infinity, end: 100 }] })).toBeNull()
    expect(readDataZoomWindow([{ start: 0, end: 10 }])).toBeNull()
  })
})
