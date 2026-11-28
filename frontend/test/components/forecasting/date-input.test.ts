import { describe, expect, it } from 'vitest'
import { formatTypedDate, parseTypedRange } from '@/components/forecasting/date-input'

describe('typed test range', () => {
  it.each([
    ['6 Jan 2025 – 12 Jan 2025'],
    ['2025-01-06 - 2025-01-12'],
    ['06/01/2025 to 12/01/2025'],
    ['Mon, 6 Jan 2025 → Sun 12 Jan 2025'],
  ])('reads %s as 6–12 January (numeric dates day-first)', (text) => {
    expect(parseTypedRange(text, 2024)).toEqual({ start: '2025-01-06', end: '2025-01-12' })
  })

  it('takes the default year when none is typed, and continues the start year into the end', () => {
    expect(parseTypedRange('6 jan - 12 jan', 2025)).toEqual({ start: '2025-01-06', end: '2025-01-12' })
    expect(parseTypedRange('30 Dec 2024 – 3 Jan', 2025)).toEqual({ start: '2024-12-30', end: '2025-01-03' })
  })

  it('orders a reversed range and treats one date as a single day', () => {
    expect(parseTypedRange('12 Jan 2025 – 6 Jan 2025', 2025)).toEqual({ start: '2025-01-06', end: '2025-01-12' })
    expect(parseTypedRange('2025-01-06', 2025)).toEqual({ start: '2025-01-06', end: '2025-01-06' })
  })

  it('rejects impossible or unreadable dates instead of rolling them over', () => {
    expect(parseTypedRange('31/02/2025', 2025)).toBeNull()
    expect(parseTypedRange('next week', 2025)).toBeNull()
  })

  it('shows dates the way it reads them back', () => {
    expect(parseTypedRange(`${formatTypedDate('2025-01-06')} – ${formatTypedDate('2025-01-12')}`, 2000)).toEqual({
      start: '2025-01-06',
      end: '2025-01-12',
    })
  })
})
