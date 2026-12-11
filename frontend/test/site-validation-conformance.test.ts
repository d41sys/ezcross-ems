import { readdirSync, readFileSync } from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { describe, expect, it } from 'vitest'

import {
  type SiteModelInput,
  type SiteValidationResult,
  type ValidationIssueCode,
  type ValidationSeverity,
  validateSiteModel,
} from '@/lib/site-validation'

interface ExpectedIssue {
  code: ValidationIssueCode
  severity: ValidationSeverity
  target_id: string
}

interface ValidationFixture {
  id: string
  description: string
  site: SiteModelInput
  expected_issues: ExpectedIssue[]
}

const currentDir = path.dirname(fileURLToPath(import.meta.url))
const fixturesDir = path.resolve(currentDir, '../../spec/site-validation-cases')

function loadFixtures(): ValidationFixture[] {
  const files = readdirSync(fixturesDir)
    .filter((file) => file.endsWith('.json'))
    .sort()
  return files.map((file) => {
    const raw = readFileSync(path.join(fixturesDir, file), 'utf-8')
    return JSON.parse(raw) as ValidationFixture
  })
}

function compareStrings(a: string, b: string): number {
  if (a < b) return -1
  if (a > b) return 1
  return 0
}

function assertConformance(
  fixture: Pick<ValidationFixture, 'id' | 'expected_issues'>,
  result: SiteValidationResult,
): void {
  const projectedActual = result.issues.map((issue) => ({
    code: issue.code,
    severity: issue.severity,
    target_id: issue.target_id,
  }))

  expect(projectedActual, `Fixture '${fixture.id}' disagreed`).toEqual(fixture.expected_issues)

  const expectedValid = !fixture.expected_issues.some((issue) => issue.severity === 'error')
  expect(result.valid, `Fixture '${fixture.id}' validity mismatch`).toBe(expectedValid)

  const sorted = [...result.issues].sort(
    (a, b) =>
      compareStrings(a.code, b.code) ||
      compareStrings(a.target_id, b.target_id) ||
      compareStrings(a.severity, b.severity),
  )
  expect(result.issues, `Fixture '${fixture.id}' issues are not deterministically sorted`).toEqual(
    sorted,
  )

  for (const issue of result.issues) {
    expect(typeof issue.message).toBe('string')
    expect(issue.message.trim().length).toBeGreaterThan(0)
  }
}

const fixtures = loadFixtures()

describe('shared site-model validation conformance (frontend)', () => {
  it('loads at least 12 shared validation fixtures', () => {
    expect(fixtures.length).toBeGreaterThanOrEqual(12)
  })

  for (const fixture of fixtures) {
    it(`matches shared fixture: ${fixture.id}`, () => {
      const result = validateSiteModel(fixture.site)
      assertConformance(fixture, result)
    })
  }
})

describe('conformance assertion detects component disagreement', () => {
  it('fails when an expected issue is missed', () => {
    const fixture: Pick<ValidationFixture, 'id' | 'expected_issues'> = {
      id: 'synthetic-missing',
      expected_issues: [
        { code: 'SELF_LOOP_CONNECTION', severity: 'error', target_id: 'conn-1' },
      ],
    }
    const disagreeing: SiteValidationResult = { valid: true, issues: [] }
    expect(() => assertConformance(fixture, disagreeing)).toThrow()
  })

  it('fails when an unexpected extra issue is emitted', () => {
    const fixture: Pick<ValidationFixture, 'id' | 'expected_issues'> = {
      id: 'synthetic-extra',
      expected_issues: [],
    }
    const disagreeing: SiteValidationResult = {
      valid: false,
      issues: [
        {
          code: 'DANGLING_CONNECTION',
          severity: 'error',
          target_id: 'conn-x',
          message: 'Unexpected error',
        },
      ],
    }
    expect(() => assertConformance(fixture, disagreeing)).toThrow()
  })

  it('fails when severity disagrees', () => {
    const fixture: Pick<ValidationFixture, 'id' | 'expected_issues'> = {
      id: 'synthetic-severity',
      expected_issues: [
        { code: 'CONFLICTING_ZERO_EXPORT_PV', severity: 'warning', target_id: 'pv-1' },
      ],
    }
    const disagreeing: SiteValidationResult = {
      valid: false,
      issues: [
        {
          code: 'CONFLICTING_ZERO_EXPORT_PV',
          severity: 'error',
          target_id: 'pv-1',
          message: 'Wrong severity',
        },
      ],
    }
    expect(() => assertConformance(fixture, disagreeing)).toThrow()
  })

  it('fails when valid flag disagrees', () => {
    const fixture: Pick<ValidationFixture, 'id' | 'expected_issues'> = {
      id: 'synthetic-valid-flag',
      expected_issues: [
        { code: 'CONFLICTING_ZERO_EXPORT_PV', severity: 'warning', target_id: 'pv-1' },
      ],
    }
    const disagreeing: SiteValidationResult = {
      valid: false,
      issues: [
        {
          code: 'CONFLICTING_ZERO_EXPORT_PV',
          severity: 'warning',
          target_id: 'pv-1',
          message: 'Warning should not flip valid to false',
        },
      ],
    }
    expect(() => assertConformance(fixture, disagreeing)).toThrow()
  })
})

describe('site validation edge cases', () => {
  it('treats an empty site model as valid', () => {
    expect(validateSiteModel({})).toEqual({ valid: true, issues: [] })
  })

  it('uses default site id and synthesized connection id when omitted', () => {
    const result = validateSiteModel({
      assets: [{ id: 'load-1', asset_type: 'ELECTRICITY_DEMAND' }],
      connections: [{ source_id: 'load-1', target_id: 'load-1', carrier: 'electricity' }],
    })
    expect(result.valid).toBe(false)
    expect(result.issues.map((i) => [i.code, i.target_id])).toEqual([
      ['MISSING_ELECTRIC_SUPPLY', 'site'],
      ['SELF_LOOP_CONNECTION', 'load-1->load-1:electricity'],
    ])
  })

  it('does not warn on zero-export PV when battery storage or curtailment is present', () => {
    const withBattery = validateSiteModel({
      id: 'befo-with-bess',
      grid_export_limit_kw: 0,
      assets: [
        { id: 'grid-1', asset_type: 'GRID' },
        { id: 'pv-1', asset_type: 'SOLAR_PV', capacity_kw: 168, curtailment_allowed: false },
        { id: 'bess-1', asset_type: 'BATTERY', capacity_kw: 50, storage_kwh: 100 },
      ],
      connections: [],
    })
    expect(withBattery).toEqual({ valid: true, issues: [] })

    const withCurtailment = validateSiteModel({
      id: 'befo-curtailable',
      grid_export_limit_kw: 0,
      assets: [
        { id: 'grid-1', asset_type: 'GRID' },
        { id: 'pv-1', asset_type: 'SOLAR_PV', capacity_kw: 168, curtailment_allowed: true },
      ],
      connections: [],
    })
    expect(withCurtailment).toEqual({ valid: true, issues: [] })
  })

  it('validates additional parameter bounds and bus carrier errors', () => {
    const result = validateSiteModel({
      id: 'edge-params',
      assets: [
        { id: 'grid-bad', asset_type: 'GRID', capacity_kw: -5, storage_kwh: 0 },
        { id: 'hp-high-cop', asset_type: 'HEAT_PUMP', capacity_kw: 50, cop: 9.5 },
        {
          id: 'chp-bad-parts',
          asset_type: 'CHP',
          capacity_kw: 100,
          efficiency: 0,
          electric_efficiency: -0.2,
          thermal_efficiency: 1.2,
        },
        {
          id: 'bess-low-init',
          asset_type: 'BATTERY',
          capacity_kw: 50,
          storage_kwh: 100,
          min_soc: 0.2,
          max_soc: 0.8,
          initial_soc: 0.1,
        },
        {
          id: 'bess-bad-init-range',
          asset_type: 'BATTERY',
          capacity_kw: 50,
          storage_kwh: 100,
          initial_soc: 1.5,
        },
        { id: 'bus-invalid-carrier', asset_type: 'BUS', carrier: 'steam' },
        { id: 'pv-ok', asset_type: 'SOLAR_PV', capacity_kw: 10 },
      ],
      connections: [
        {
          id: 'conn-bad-bus',
          source_id: 'pv-ok',
          target_id: 'bus-invalid-carrier',
          carrier: 'electricity',
        },
      ],
    })
    expect(result.valid).toBe(false)
    expect(result.issues.map((i) => [i.code, i.target_id])).toEqual([
      ['CARRIER_MISMATCH', 'conn-bad-bus'],
      ['CONFLICTING_SOC_BOUNDS', 'bess-bad-init-range'],
      ['CONFLICTING_SOC_BOUNDS', 'bess-low-init'],
      ['INVALID_CAPACITY', 'grid-bad'],
      ['INVALID_EFFICIENCY', 'chp-bad-parts'],
      ['INVALID_EFFICIENCY', 'hp-high-cop'],
    ])
  })
})
