/** Deterministic 24 h tariff previews matching the backend `DailyPreview` shape. */

const HOURS = Array.from({ length: 24 }, (_, h) => h)

/** NL dynamic contract: day-ahead €/kWh incl. energy tax, evening peak 17–21 h, midday solar dip. */
export const nlDynamicPreview = {
  hours: HOURS,
  import_prices: HOURS.map((h) =>
    Number((0.21 + 0.09 * Math.max(0, Math.sin(((h - 14) / 10) * Math.PI)) - 0.05 * Math.max(0, Math.sin(((h - 9) / 8) * Math.PI))).toFixed(3)),
  ),
  export_price: 0.07,
  peak_hours: [17, 18, 19, 20, 21],
  shoulder_hours: [7, 8, 9, 15, 16, 22],
  offpeak_hours: [0, 1, 2, 3, 4, 5, 6, 10, 11, 12, 13, 14, 23],
  currency: 'EUR',
  country: 'NL',
}

/** BE time-of-use: three flat bands (peak 0.34, shoulder 0.27, off-peak 0.19 €/kWh). */
export const beTimeOfUsePreview = {
  hours: HOURS,
  import_prices: HOURS.map((h) => (h >= 17 && h <= 21 ? 0.34 : (h >= 7 && h <= 16) || h === 22 ? 0.27 : 0.19)),
  export_price: 0.045,
  peak_hours: [17, 18, 19, 20, 21],
  shoulder_hours: [7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 22],
  offpeak_hours: [0, 1, 2, 3, 4, 5, 6, 23],
  currency: 'EUR',
  country: 'BE',
}

export const sessionFixture = { user: { accessToken: 'storybook-token' }, expires: '2099-01-01T00:00:00.000Z' }
