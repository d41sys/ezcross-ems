/** What the year cards of an hourly run show, counted over the same values as its line chart. */

export const HOURS_PER_DAY = 24
/** Under a week there is no pattern to see. */
export const MIN_OVERVIEW_HOURS = 7 * HOURS_PER_DAY

/** Values are stored to a watt: less than this over the limit is rounding. */
const ROUNDING_KW = 0.002
/** From this share of the limit on, the connection counts as heavily used. */
export const HEAVY_USE_SHARE = 0.9

export interface HourValue {
  hour: number
  value: number
}

/** The highest and the lowest hour, the first of each when several are; null without values. */
export function findExtremes(values: readonly number[]): { highest: HourValue; lowest: HourValue } | null {
  let highest: HourValue | null = null
  let lowest: HourValue | null = null
  values.forEach((value, hour) => {
    if (!Number.isFinite(value)) return
    if (highest == null || value > highest.value) highest = { hour, value }
    if (lowest == null || value < lowest.value) lowest = { hour, value }
  })
  return highest && lowest ? { highest, lowest } : null
}

/** The values from the highest to the lowest. */
export function durationCurve(values: readonly number[]): number[] {
  return values.filter(Number.isFinite).sort((a, b) => b - a)
}

/** How many hours of a duration curve are at or above a value of it, equal hours included. */
export function hoursFrom(curve: readonly number[], value: number): number {
  return curve.lastIndexOf(value) + 1
}

export interface LimitUse {
  /** Hours from `HEAVY_USE_SHARE` of the limit on, those above it included. */
  heavy: number
  above: number
}

/** For how many hours a connection is near or above its limit, in either direction. */
export function countLimitUse(values: readonly number[], limitKw: number): LimitUse {
  let heavy = 0
  let above = 0
  for (const value of values) {
    const power = Math.abs(value)
    if (power >= limitKw * HEAVY_USE_SHARE) heavy += 1
    if (power > limitKw + ROUNDING_KW) above += 1
  }
  return { heavy, above }
}
