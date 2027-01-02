import { describe, expect, it } from 'vitest'
import { dateToZonedTime, nextScheduledRun, zonedTimeToDate } from '@/components/forecasting/workbench-pickers'

describe('schedule wall-clock time in the picked timezone', () => {
  it('reads the time in the picked zone, not the browser zone', () => {
    expect(zonedTimeToDate('2026-09-28T13:44', 'Asia/Ho_Chi_Minh').toISOString()).toBe('2026-09-28T06:44:00.000Z')
    expect(zonedTimeToDate('2026-09-28T13:44', 'Europe/Amsterdam').toISOString()).toBe('2026-09-28T11:44:00.000Z')
  })

  it('uses the offset in force on that date across a DST change', () => {
    // Amsterdam switches to CEST at 02:00 on 29 March 2026: 03:30 that morning is UTC+2.
    expect(zonedTimeToDate('2026-03-29T03:30', 'Europe/Amsterdam').toISOString()).toBe('2026-03-29T01:30:00.000Z')
    expect(zonedTimeToDate('2026-03-28T03:30', 'Europe/Amsterdam').toISOString()).toBe('2026-03-28T02:30:00.000Z')
  })

  it('keeps the time of day of a repeated run when the clock changes', () => {
    // 08:00 in Amsterdam, on the day before the clock goes forward.
    const first = new Date('2026-03-28T07:00:00Z')
    const next = (now: string) => nextScheduledRun(first, 1, Date.parse(now), 'Europe/Amsterdam').toISOString()
    expect(next('2026-03-28T07:00:00Z')).toBe('2026-03-29T06:00:00.000Z')
    expect(next('2026-03-30T06:30:00Z')).toBe('2026-03-31T06:00:00.000Z')
  })

  it('shows a saved first run back in its own zone', () => {
    expect(dateToZonedTime(new Date('2026-09-28T06:44:00Z'), 'Asia/Ho_Chi_Minh')).toBe('2026-09-28T13:44')
    expect(dateToZonedTime(new Date('2026-03-29T01:30:00Z'), 'Europe/Amsterdam')).toBe('2026-03-29T03:30')
  })
})
