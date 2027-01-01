import { describe, expect, it } from 'vitest'

import { missingProfiles, startYear } from '@/components/charts/comparison-profiles'
import type { BuildingProfileSummary } from '@/lib/api'

const stored = (...items: [BuildingProfileSummary['kind'], number][]): BuildingProfileSummary[] =>
  items.map(([kind, year]) => ({ kind, year, row_count: 8760 }))

describe('the year of a comparison', () => {
  it('moves to the newest year with both profiles, whatever the order of the uploads', () => {
    expect(startYear(stored(['pv', 2024], ['demand', 2025], ['pv', 2025], ['demand', 2024]), 2021)).toBe(2025)
  })

  it('stays on a chosen year that can run', () => {
    expect(startYear(stored(['demand', 2024], ['pv', 2024], ['demand', 2025], ['pv', 2025]), 2024)).toBe(2024)
  })

  it('is not ready when the two profiles are of different years', () => {
    const profiles = stored(['demand', 2025], ['pv', 2024])
    expect(startYear(profiles, 2021)).toBe(2025)
    expect(missingProfiles(profiles, 2025)).toBe('No PV profile for 2025 yet')
  })

  it('names the years that can run when the chosen one cannot', () => {
    expect(missingProfiles(stored(['demand', 2025], ['pv', 2025]), 2021)).toBe(
      'No demand or PV profile for 2021. Ready to run: 2025.',
    )
  })

  it('asks for both profiles when nothing is stored, and for nothing when both are', () => {
    expect(startYear([], 2021)).toBe(2021)
    expect(missingProfiles([], 2021)).toBe('Upload both demand and PV profiles first')
    expect(missingProfiles(stored(['demand', 2025], ['pv', 2025]), 2025)).toBe('')
  })
})
