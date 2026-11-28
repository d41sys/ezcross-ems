/**
 * Tests for the multi-scenario compare page utility functions.
 * We test the pure logic (monthly aggregation, best-value detection) without
 * mounting the full page (which requires next-auth & router providers).
 */
import { describe, it, expect } from 'vitest'

// ── Inline the pure helpers from compare/page.tsx so we can unit-test them ──

/** Aggregate hourly series to 12 monthly totals (same logic as in page.tsx). */
function hourlyToMonthly(hourly: number[]): number[] {
  const daysInMonth = [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
  const monthly: number[] = []
  let h = 0
  for (const days of daysInMonth) {
    const hoursInMonth = days * 24
    const slice = hourly.slice(h, h + hoursInMonth)
    monthly.push(slice.reduce((s, v) => s + v, 0))
    h += hoursInMonth
  }
  return monthly
}

/** Return the index of the best value in an array (lower or higher wins). */
function getBestIdx(vals: (number | null)[], lowerBetter: boolean): number {
  let bestIdx = -1
  let bestVal: number | null = null
  vals.forEach((v, i) => {
    if (v == null) return
    if (bestVal == null || (lowerBetter ? v < bestVal : v > bestVal)) {
      bestVal = v
      bestIdx = i
    }
  })
  return bestIdx
}

// ── Tests ────────────────────────────────────────────────────────────────────

describe('hourlyToMonthly', () => {
  it('returns 12 monthly totals for a full year of hourly data', () => {
    const hourly = new Array(8760).fill(1)
    const monthly = hourlyToMonthly(hourly)
    expect(monthly).toHaveLength(12)
    // January = 31 * 24 = 744 hours → sum = 744
    expect(monthly[0]).toBe(31 * 24)
    // February = 28 * 24 = 672 hours (non-leap)
    expect(monthly[1]).toBe(28 * 24)
    // Total should equal 8760
    expect(monthly.reduce((a, b) => a + b, 0)).toBe(8760)
  })

  it('handles an empty array gracefully', () => {
    const monthly = hourlyToMonthly([])
    expect(monthly).toHaveLength(12)
    expect(monthly.every((v) => v === 0)).toBe(true)
  })

  it('weights values correctly (higher months return higher sums)', () => {
    // Months 0 and 6 both have 31 days, so they should sum equally if values are uniform
    const hourly = new Array(8760).fill(2)
    const monthly = hourlyToMonthly(hourly)
    expect(monthly[0]).toBe(monthly[6]) // Jan and Jul both 31d
    expect(monthly[1]).toBeLessThan(monthly[0]) // Feb (28d) < Jan (31d)
  })
})

describe('getBestIdx (higher is better)', () => {
  it('returns the index of the highest value', () => {
    expect(getBestIdx([10, 20, 15], false)).toBe(1)
  })

  it('returns 0 when all values are equal', () => {
    expect(getBestIdx([5, 5, 5], false)).toBe(0)
  })

  it('skips null values', () => {
    expect(getBestIdx([null, 30, 20], false)).toBe(1)
  })

  it('returns -1 when all values are null', () => {
    expect(getBestIdx([null, null], false)).toBe(-1)
  })
})

describe('getBestIdx (lower is better)', () => {
  it('returns the index of the lowest value', () => {
    expect(getBestIdx([100, 50, 80], true)).toBe(1)
  })

  it('handles a single value', () => {
    expect(getBestIdx([42], true)).toBe(0)
  })
})
