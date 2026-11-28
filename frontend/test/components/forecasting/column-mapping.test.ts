import { describe, expect, it } from 'vitest'

import { guessTargetColumn, guessTimestampColumn } from '@/components/forecasting/use-forecast-workbench'

// Header of the demo demand dataset (data_with_avg_weather_openmeteo.csv).
const DEMAND = ['DateTime', 'Nominatie [kWh]', 'Realisatie [kWh]', 'Onbalans Vol [kWh]', 'hour', 'day_of_week', 'temperature_2m']

describe('forecast column auto-mapping', () => {
  it('picks the realised load, never the nominated schedule, for electric demand', () => {
    expect(guessTimestampColumn(DEMAND)).toBe('DateTime')
    expect(guessTargetColumn(DEMAND, 'electric_demand')).toBe('Realisatie [kWh]')
  })

  it('leaves the target empty when the dataset has no column for the forecast type', () => {
    expect(guessTargetColumn(DEMAND, 'pv_generation')).toBeNull()
    expect(guessTargetColumn(DEMAND, 'market_price')).toBeNull()
    expect(guessTargetColumn(DEMAND, 'heat_demand')).toBeNull()
  })

  it('leaves the target empty when several columns fit', () => {
    expect(guessTargetColumn(['timestamp', 'load_site_a', 'load_site_b'], 'electric_demand')).toBeNull()
  })
})
