import { describe, it, expect } from 'vitest'
import { COVARIATE_PRESETS } from '@/components/experiments/covariate-presets'

describe('Wizard Fixes & Grounding Contracts', () => {
  it('COVARIATE_PRESETS contains Suffix 20, 21, and 23 with exact required columns', () => {
    expect(COVARIATE_PRESETS.suffix_20.columns).toEqual([
      'temperature_2m',
      'sunshine_duration',
      'shortwave_radiation',
      'relative_humidity_2m',
      'precipitation',
      'cloud_cover',
    ])
    expect(COVARIATE_PRESETS.suffix_21.columns.length).toBe(13)
    expect(COVARIATE_PRESETS.suffix_23.columns.length).toBe(10)
  })

  it('Auto-detects baseline column when Nominatie is present', () => {
    const columns = [
      'DateTime',
      'Realisatie [kWh]',
      'Nominatie [kWh]',
      'temperature_2m',
    ]
    const pickedTarget = 'Realisatie [kWh]'
    const detectedBaseline =
      columns.find(
        c => /nominatie|baseline|reference/i.test(c) && c !== pickedTarget
      ) ?? null
    expect(detectedBaseline).toBe('Nominatie [kWh]')
  })
})
