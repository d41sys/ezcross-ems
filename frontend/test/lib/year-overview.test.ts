import { describe, expect, it } from 'vitest'

import { countLimitUse, durationCurve, findExtremes, hoursFrom } from '@/lib/year-overview'

describe('year overview', () => {
  const grid = [4, -12, 10, 9, 10.001, 10.5, 0]

  it('finds the first highest and the first lowest hour', () => {
    expect(findExtremes([...grid, 10.5, -12])).toEqual({ highest: { hour: 5, value: 10.5 }, lowest: { hour: 1, value: -12 } })
    expect(findExtremes([])).toBeNull()
  })

  it('orders the hours from the highest to the lowest and leaves the run as it was', () => {
    expect(durationCurve(grid)).toEqual([10.5, 10.001, 10, 9, 4, 0, -12])
    expect(grid[0]).toBe(4)
  })

  it('counts every hour of equal power at that power', () => {
    expect([10, 4, 0].map((value) => hoursFrom([10, 10, 4, 0, 0, 0], value))).toEqual([2, 3, 6])
  })

  it('counts import and export at the limit, and does not take rounding for more than the limit', () => {
    expect(countLimitUse(grid, 10)).toEqual({ heavy: 5, above: 2 })
  })
})
