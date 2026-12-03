import { describe, expect, it } from 'vitest'

import { clockOf, splitDispatchDays } from '@/components/dashboard/dispatch-days'

describe('splitDispatchDays', () => {
  it('names days from ISO stamps in their own offset, and keeps a short last day', () => {
    const rows = [
      { timestamp: '2025-05-06T23:00:00+02:00' },
      { timestamp: '2025-05-06T23:30:00+02:00' },
      { timestamp: '2025-05-07T00:00:00+02:00' },
    ]
    expect(splitDispatchDays(rows)).toMatchObject([
      { from: 0, to: 2, title: expect.stringMatching(/Tue.*06 May 2025/) },
      { from: 2, to: 3, title: expect.stringMatching(/Wed.*07 May 2025/) },
    ])
  })

  it('splits where the dated label changes', () => {
    const days = splitDispatchDays([{ t: 'Mon 05 May 23:00' }, { t: 'Tue 06 May 00:00' }, { t: 'Tue 06 May 01:00' }])
    expect(days.map(({ from, to, title }) => [from, to, title])).toEqual([
      [0, 1, 'Mon 05 May'],
      [1, 3, 'Tue 06 May'],
    ])
    expect(clockOf('Tue 06 May 01:00')).toBe('01:00')
  })

  it('counts days by time step when the clock only wraps, even across a gap', () => {
    // 15-minute cadence is 96 steps a day; steps 0-1 are day one, 96 is day two, 192 is day three.
    const rows = [0, 1, 96, 192].map((timeStep) => ({ t: `${String(Math.floor((timeStep * 15) / 60) % 24).padStart(2, '0')}:${String((timeStep * 15) % 60).padStart(2, '0')}`, timeStep }))
    expect(splitDispatchDays(rows).map(({ from, to }) => [from, to])).toEqual([[0, 2], [2, 3], [3, 4]])
  })

  it('starts a day where an HH:MM clock runs back when no time step is stored', () => {
    const rows = ['22:00', '23:00', '00:00', '01:00'].map((t) => ({ t }))
    expect(splitDispatchDays(rows).map(({ from, to, title }) => [from, to, title])).toEqual([
      [0, 2, null],
      [2, 4, null],
    ])
  })

  it('reads an ISO stamp stored in t, and shows only its clock inside the day', () => {
    const days = splitDispatchDays([{ t: '2025-07-01T23:45:00' }, { t: '2025-07-02T00:00:00' }])
    expect(days).toMatchObject([
      { from: 0, to: 1, title: expect.stringMatching(/Tue.*01 Jul 2025/) },
      { from: 1, to: 2, title: expect.stringMatching(/Wed.*02 Jul 2025/) },
    ])
    expect(clockOf('2025-07-02T00:00:00')).toBe('00:00')
  })

  it('is one day without a clock, and none without rows', () => {
    expect(splitDispatchDays([{ t: 't1' }, { t: 't2' }])).toEqual([{ from: 0, to: 2, title: null }])
    expect(splitDispatchDays([])).toEqual([])
  })
})
