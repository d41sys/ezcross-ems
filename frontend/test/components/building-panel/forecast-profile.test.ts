import { describe, expect, it } from 'vitest'

import { forecastToProfileCsv } from '@/components/building-panel/forecast-profile'

interface Row {
  timestamp: string
  forecasted: number
}

const hours = (count: number, start = Date.UTC(2025, 0, 1), value = 2): Row[] =>
  Array.from({ length: count }, (_, i) => ({ timestamp: new Date(start + i * 3_600_000).toISOString().slice(0, 19), forecasted: value }))

describe('forecastToProfileCsv', () => {
  it('writes a full hourly year in the demand and PV upload format, keeping the timestamps as they are', () => {
    const demand = forecastToProfileCsv(hours(8760), 'demand')
    expect(demand).toMatchObject({ ok: true, year: 2025, hours: 8760 })
    const pv = forecastToProfileCsv(hours(8760).map((row) => ({ ...row, timestamp: `${row.timestamp}+02:00` })), 'pv')
    if (!demand.ok || !pv.ok) throw new Error('expected both profiles to be accepted')
    expect(demand.csv.split('\n').slice(0, 2)).toEqual(['timestamp,demand_kW', '2025-01-01 00:00:00,2.000000'])
    expect(pv.csv.split('\n').slice(0, 2)).toEqual(['timestamp,generation_kW', '2025-01-01 00:00:00,2.000000'])
  })

  it('refuses a run that covers less than the year rather than repeating or padding it', () => {
    expect(forecastToProfileCsv(hours(336), 'demand')).toEqual({
      ok: false,
      reason: 'The run covers 336 h; an annual profile needs 8,760 consecutive hours.',
    })
    expect(forecastToProfileCsv([], 'demand')).toMatchObject({ ok: false })
  })

  it('refuses gaps, repeated hours and sub-hourly steps', () => {
    const rows = hours(8760)
    expect(forecastToProfileCsv([...rows.slice(0, 100), ...rows.slice(101)], 'demand')).toMatchObject({ ok: false, reason: expect.stringMatching(/gaps/) })
    expect(forecastToProfileCsv([...rows.slice(0, 100), rows[99], ...rows.slice(100)], 'demand')).toMatchObject({ ok: false, reason: expect.stringMatching(/gaps/) })
    expect(forecastToProfileCsv([{ timestamp: '2025-01-01T00:15:00', forecasted: 1 }], 'demand')).toMatchObject({ ok: false, reason: expect.stringMatching(/hourly/) })
  })

  it('refuses negative or non-finite values and a year that does not start on 1 January', () => {
    expect(forecastToProfileCsv(hours(8760).map((row, i) => (i === 5 ? { ...row, forecasted: -1 } : row)), 'pv')).toMatchObject({
      ok: false,
      reason: expect.stringMatching(/non-negative/),
    })
    expect(forecastToProfileCsv(hours(8760).map((row, i) => (i === 5 ? { ...row, forecasted: Number.NaN } : row)), 'pv')).toMatchObject({ ok: false })
    expect(forecastToProfileCsv(hours(8760, Date.UTC(2025, 5, 1)), 'demand')).toMatchObject({ ok: false, reason: expect.stringMatching(/1 January/) })
  })
})
