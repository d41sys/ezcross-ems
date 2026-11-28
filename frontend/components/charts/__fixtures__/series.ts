/**
 * Deterministic hourly series for chart stories (8760 h, non-leap year).
 * Shapes follow an NL energy community: 420 households, 480 kWp rooftop PV,
 * a 250 kWh BESS and day-ahead prices on EPEX NL.
 */

const HOURS_PER_YEAR = 8760

/** Community electric load in kW: winter peak, evening peak, weekday bump. */
function communityLoadKw(hour: number): number {
  const day = Math.floor(hour / 24)
  const h = hour % 24
  const seasonal = 1 + 0.35 * Math.cos((2 * Math.PI * (day - 15)) / 365)
  const diurnal = 0.55 + 0.25 * Math.sin((Math.PI * (h - 6)) / 12) + 0.45 * Math.exp(-((h - 19) ** 2) / 6)
  const weekday = day % 7 < 5 ? 1.05 : 0.92
  return Math.round(310 * seasonal * diurnal * weekday * 10) / 10
}

/** Rooftop PV output in kW for 480 kWp at 52°N. */
function pvOutputKw(hour: number): number {
  const day = Math.floor(hour / 24)
  const h = hour % 24
  const dayLength = 12 + 4.3 * Math.sin((2 * Math.PI * (day - 80)) / 365)
  const sunrise = 12.5 - dayLength / 2
  const sunset = 12.5 + dayLength / 2
  if (h < sunrise || h > sunset) return 0
  const elevation = Math.sin((Math.PI * (h - sunrise)) / dayLength)
  const seasonalPeak = 0.45 + 0.35 * Math.sin((2 * Math.PI * (day - 80)) / 365)
  const cloud = 0.7 + 0.3 * Math.abs(Math.sin(day * 1.7))
  return Math.round(480 * seasonalPeak * elevation * cloud * 10) / 10
}

/** Day-ahead price in €/MWh with duck-curve midday dip. */
function dayAheadPriceEurMwh(hour: number): number {
  const day = Math.floor(hour / 24)
  const h = hour % 24
  const base = 82 + 18 * Math.cos((2 * Math.PI * (day - 15)) / 365)
  const evening = 55 * Math.exp(-((h - 19) ** 2) / 4)
  const solarDip = -40 * Math.exp(-((h - 13) ** 2) / 5) * (0.5 + 0.5 * Math.sin((2 * Math.PI * (day - 80)) / 365))
  return Math.round((base + evening + solarDip) * 100) / 100
}

export const yearlyLoadKw: number[] = Array.from({ length: HOURS_PER_YEAR }, (_, h) => communityLoadKw(h))
export const yearlyPvKw: number[] = Array.from({ length: HOURS_PER_YEAR }, (_, h) => pvOutputKw(h))
export const yearlyPriceEurMwh: number[] = Array.from({ length: HOURS_PER_YEAR }, (_, h) => dayAheadPriceEurMwh(h))
