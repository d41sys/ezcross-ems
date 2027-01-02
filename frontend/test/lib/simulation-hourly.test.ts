import { describe, it, expect } from 'vitest'

import type { EnvironmentRun } from '@/lib/api'
import { DEFAULT_SIMULATION_YEAR, extractHourlyRun, hourlyLabels } from '@/lib/simulation-hourly'
import type { TroefSeries, TroefSimResult } from '@/lib/visualization-utils'

// ── hourlyLabels ─────────────────────────────────────────────────────────────

describe('hourlyLabels', () => {
  it('starts at midnight on 1 January and steps one hour per sample', () => {
    const labels = hourlyLabels(2025)
    expect(labels).toHaveLength(8760)
    expect(labels.slice(0, 2)).toEqual(['Jan 01 00:00', 'Jan 01 01:00'])
    expect(labels[24]).toBe('Jan 02 00:00')
    expect(labels[8759]).toBe('Dec 31 23:00')
  })

  it('follows the calendar of a leap year: 29 February exists and 8 760 hours end on 30 December', () => {
    const labels = hourlyLabels(2024)
    expect(labels[59 * 24]).toBe('Feb 29 00:00')
    expect(labels[8759]).toBe('Dec 30 23:00')
  })

  it('labels exactly the number of samples it is given', () => {
    expect(hourlyLabels(2025, 48)).toHaveLength(48)
  })
})

// ── extractHourlyRun ─────────────────────────────────────────────────────────

const HOURLY_SERIES: TroefSeries = {
  demand: [10, 12],
  pv: [0, 3],
  grid_import: [10, 9],
  grid_export: [0, 0],
  battery_charge: [0, 0],
  battery_discharge: [0, 0],
  soc: [0.5, 0.5],
  net_load: [10, 9],
}

function hourlyRun(
  result: Partial<TroefSimResult>,
  simulationRows?: Array<Record<string, unknown>>,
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
        kpis: { sc: 0.7, ss: 0.4, bess: 0.5, fp: 0.2, cap: 200, cost: 1000 },
        series: HOURLY_SERIES,
        hidden_fields: {},
        ...result,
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

describe('extractHourlyRun', () => {
  it('reads the connection limit of the experiment, and none when it is not set', () => {
    const limit = (powerContract: string) =>
      extractHourlyRun(hourlyRun({}, [{ id: 'sim-1', powerContract }]), 'sim-1')?.config.gridLimitKw
    expect(limit('100.00')).toBe(100)
    expect(limit('0')).toBeNull()
  })

  it('reads the simulated year and SoC band from the run snapshot before the current row', () => {
    const run = hourlyRun({}, [{ id: 'sim-1', year: '2024', socMin: '20.00', socMax: '90.00' }])
    const current = { id: 'sim-1', year: '2026', socMin: '5', socMax: '95' }

    expect(extractHourlyRun(run, 'sim-1', current)).toEqual({
      source: { environmentId: 7, runId: 1, simulationId: 'sim-1' },
      series: HOURLY_SERIES,
      config: { year: 2024, batteryCapacityKwh: 200, gridLimitKw: null, socMinPct: 20, socMaxPct: 90, socUnit: 'fraction' },
      sampleInputs: null,
      withoutPvFile: false,
      batteryResetDaily: false,
      dataUsed: null,
    })
  })

  it('reads a community run from its own result, not from the experiment row', () => {
    const run = hourlyRun(
      {
        lec_series: {},
        hidden_fields: {
          soc_unit: 'fraction',
          soc_min: 0.1,
          soc_max: 0.95,
          data_used: {
            year: 2025,
            network: 'default',
            group_limit_kw: 500,
            building_limit_kw: 500,
            batteries_not_counted: ['Spare'],
            buildings: [
              { name: 'A', demand: 'stored', pv: 'none', pv_other_years: [2024] },
              { name: 'B', demand: 'sample', pv: 'estimated', pv_other_years: [] },
            ],
          },
        },
      } as Partial<TroefSimResult>,
      [{ id: 'sim-1', year: '2021', socMin: '20', socMax: '90', batteryScale: '1', batteryCapacity: '200' }],
    )

    const hourly = extractHourlyRun(run, 'sim-1')
    expect(hourly?.config).toMatchObject({ year: 2025, gridLimitKw: 500, socMinPct: 10, socMaxPct: 95 })
    expect(hourly?.series.soc).toEqual([0.5, 0.5])
    expect(hourly?.dataUsed).toEqual(
      expect.arrayContaining([
        { label: 'Sample load', value: 'B', caution: true },
        { label: 'Estimated PV', value: 'B', caution: true },
        { label: 'No PV', value: 'A (stored PV is for 2024)' },
        { label: 'Battery not counted', value: 'Spare (in no building)', caution: true },
      ]),
    )
  })

  it('reads the SoC of an older community run as percent and its year as 2024', () => {
    const run = hourlyRun(
      { lec_series: {}, series: { ...HOURLY_SERIES, soc: [50, 90] } } as Partial<TroefSimResult>,
      [{ id: 'sim-1', year: '2021', socMin: '20', socMax: '90' }],
    )

    const hourly = extractHourlyRun(run, 'sim-1')
    expect(hourly?.series.soc).toEqual([0.5, 0.9])
    expect(hourly?.config).toMatchObject({ year: 2024, socMinPct: null, socMaxPct: null })
  })

  it('tells results of the older calculation, which reset the battery every day, from the others', () => {
    const series = { ...HOURLY_SERIES, battery_discharge: [1, 0] }
    const wasReset = (result: Partial<TroefSimResult>) =>
      extractHourlyRun(hourlyRun({ series, ...result }), 'sim-1')?.batteryResetDaily

    expect(wasReset({})).toBe(true)
    expect(wasReset({ soc_start: 0 })).toBe(false)
    expect(wasReset({ hidden_fields: { algorithm: 'ai_dispatch' } })).toBe(false)
    expect(wasReset({ lec_series: {} } as Partial<TroefSimResult>)).toBe(false)
    expect(wasReset({ series: HOURLY_SERIES })).toBe(false)
  })

  it('falls back to the current row and reads fractional SoC limits as percent', () => {
    const config = extractHourlyRun(hourlyRun({}), 'sim-1', { id: 'sim-1', year: '2023', socMin: 0.1, socMax: 0.8 })?.config
    expect(config).toMatchObject({ year: 2023, socMinPct: 10, socMaxPct: 80 })
  })

  it('uses the backend default year and draws no SoC band when no row describes the run', () => {
    const config = extractHourlyRun(hourlyRun({}), 'sim-1')?.config
    expect(config).toMatchObject({ year: DEFAULT_SIMULATION_YEAR, socMinPct: null, socMaxPct: null })
  })

  it('marks AI-dispatch SoC as kWh and takes the capacity from the row when the run reports none', () => {
    const run = hourlyRun(
      {
        kpis: { sc: 0.7, ss: 0.4, bess: 0.5, fp: 0.2, cap: 0, cost: 1000 },
        hidden_fields: { algorithm: 'ai_dispatch' },
      },
      [{ id: 'sim-1', batteryScale: '1.50', batteryCapacity: '200.00' }],
    )
    expect(extractHourlyRun(run, 'sim-1')?.config).toMatchObject({ batteryCapacityKwh: 300, socUnit: 'kwh' })
  })

  it('returns null when the run has no hourly samples for the simulation', () => {
    const empty = { ...HOURLY_SERIES, demand: [] }
    expect(extractHourlyRun(hourlyRun({ series: empty }), 'sim-1')).toBeNull()
    expect(extractHourlyRun(hourlyRun({}), 'sim-2')).toBeNull()
  })
})
