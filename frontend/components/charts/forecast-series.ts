import type { EnergyTimeSeriesSeries } from './energy-time-series-chart'

export interface ForecastSeriesInput {
  /** Observed values; `null`/NaN samples are gaps. */
  actual?: ReadonlyArray<number | null | undefined>
  /** Median (P50) forecast. */
  forecast?: ReadonlyArray<number | null | undefined>
  /** Lower / upper quantile (P10 / P90); drawn as their own lines when both are present. */
  lower?: ReadonlyArray<number | null | undefined>
  upper?: ReadonlyArray<number | null | undefined>
  unit?: string
  actualLabel?: string
  forecastLabel?: string
  /** Also draw the per-step error (forecast − actual) as bars from the zero line. */
  error?: boolean
}

const toValues = (values: ReadonlyArray<number | null | undefined>) =>
  values.map((value) => (typeof value === 'number' && Number.isFinite(value) ? value : Number.NaN))

/**
 * Actual vs forecast as `EnergyTimeSeriesChart` series, shared by every forecast view: actual solid,
 * forecast dashed, the P10–P90 interval as one shaded band (a prediction interval is an area, not two
 * lines), and optionally the error as bars from zero. Each toggles in the legend. Empty inputs are left
 * out, so a history preview is just the actual line.
 */
export function forecastSeries({
  actual = [],
  forecast = [],
  lower = [],
  upper = [],
  unit = 'kW',
  actualLabel = 'Actual',
  forecastLabel = 'Forecast',
  error = false,
}: ForecastSeriesInput): EnergyTimeSeriesSeries[] {
  const series: EnergyTimeSeriesSeries[] = []
  if (actual.length > 0) {
    // With an interval band the actual line drops its fade so the band stays readable.
    const banded = lower.length > 0 && upper.length > 0 && forecast.length > 0
    series.push({ id: 'actual', label: actualLabel, unit, axis: 'power', color: 'var(--series-cat-1)', ...(banded ? { fillOpacity: 0 } : {}), values: toValues(actual) })
  }
  if (forecast.length > 0) {
    // Fades under several overlapping forecast lines would muddy the actual line.
    series.push({ id: 'forecast', label: forecastLabel, unit, axis: 'power', color: 'var(--series-cat-2)', dashed: true, fillOpacity: 0, values: toValues(forecast) })
    if (lower.length > 0 && upper.length > 0) {
      series.push({ id: 'p10-p90', label: 'P10–P90', unit, axis: 'power', color: 'var(--series-cat-2)', fillOpacity: 0.16, lower: toValues(lower), values: toValues(upper) })
    }
    if (error && actual.length === forecast.length) {
      const a = toValues(actual)
      const f = toValues(forecast)
      series.push({
        id: 'error',
        label: 'Error',
        unit,
        axis: 'power',
        kind: 'bar',
        color: 'var(--danger-solid)',
        negativeColor: 'var(--info-solid)',
        fillOpacity: 0.7,
        values: f.map((v, i) => v - a[i]),
      })
    }
  }
  return series
}
