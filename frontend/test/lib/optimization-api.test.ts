import { describe, it, expect, vi, afterEach } from 'vitest'
import { toRankingRequest } from '@/lib/api/algorithm-ranking'
import {
  extractCiArrays,
  formatConfidenceMetric,
} from '@/lib/api/confidence-intervals'
import type { HourlyConfidenceBand } from '@/lib/api/confidence-intervals'

// Mock the apiFetch module
vi.mock('@/lib/api/core', () => ({
  apiFetch: vi.fn(),
}))

// ── toRankingRequest (pure function, no API calls needed) ─────────────────

describe('toRankingRequest', () => {
  afterEach(() => vi.restoreAllMocks())

  it('converts algorithm results to ranking request format', () => {
    const algorithms = [
      { name: 'SAC', cost_eur: 120.5, solve_time_s: 0.008, violations: 0 },
      { name: 'MILP', cost_eur: 100.0, solve_time_s: 5.2, violations: 0 },
      { name: 'PPO', cost_eur: 130.0, solve_time_s: 0.01, violations: 2 },
    ]

    const result = toRankingRequest(algorithms)

    expect(result.algorithm_results).toHaveLength(3)
    expect(result.algorithm_results[0]).toEqual({
      algorithm: 'SAC',
      cost_eur: 120.5,
      solve_time_s: 0.008,
      violations: 0,
    })
    expect(result.algorithm_results[2]).toEqual({
      algorithm: 'PPO',
      cost_eur: 130.0,
      solve_time_s: 0.01,
      violations: 2,
    })
  })

  it('defaults violations to 0 when not provided', () => {
    const algorithms = [
      { name: 'SAC', cost_eur: 100, solve_time_s: 1 },
    ]

    const result = toRankingRequest(algorithms)
    expect(result.algorithm_results[0].violations).toBe(0)
  })

  it('passes through custom weights', () => {
    const algorithms = [{ name: 'SAC', cost_eur: 100 }]
    const weights = {
      cost_weight: 0.5,
      speed_weight: 0.3,
      reliability_weight: 0.1,
      explainability_weight: 0.1,
    }

    const result = toRankingRequest(algorithms, weights)

    expect(result.cost_weight).toBe(0.5)
    expect(result.speed_weight).toBe(0.3)
    expect(result.reliability_weight).toBe(0.1)
    expect(result.explainability_weight).toBe(0.1)
  })

  it('omits undefined weights', () => {
    const algorithms = [{ name: 'SAC', cost_eur: 100 }]

    const result = toRankingRequest(algorithms)

    expect(result.cost_weight).toBeUndefined()
    expect(result.speed_weight).toBeUndefined()
    expect(result.reliability_weight).toBeUndefined()
    expect(result.explainability_weight).toBeUndefined()
  })

  it('handles empty algorithm list', () => {
    const result = toRankingRequest([])
    expect(result.algorithm_results).toEqual([])
  })

  it('handles partial algorithm data', () => {
    const algorithms = [{ name: 'RuleBased' }]

    const result = toRankingRequest(algorithms)
    expect(result.algorithm_results[0]).toEqual({
      algorithm: 'RuleBased',
      cost_eur: undefined,
      solve_time_s: undefined,
      violations: 0,
    })
  })
})

// ── API function signatures ──────────────────────────────────────────────

describe('algorithm-ranking API functions', () => {
  afterEach(() => vi.restoreAllMocks())

  it('exports rankAlgorithms function', async () => {
    const { rankAlgorithms } = await import('@/lib/api/algorithm-ranking')
    expect(typeof rankAlgorithms).toBe('function')
  })

  it('exports getRankingPresets function', async () => {
    const { getRankingPresets } = await import('@/lib/api/algorithm-ranking')
    expect(typeof getRankingPresets).toBe('function')
  })
})

describe('algorithm-comparison API functions', () => {
  afterEach(() => vi.restoreAllMocks())

  it('exports compareAlgorithms function', async () => {
    const { compareAlgorithms } = await import('@/lib/api/algorithm-comparison')
    expect(typeof compareAlgorithms).toBe('function')
  })

  it('exports getAlgorithmComparison function', async () => {
    const { getAlgorithmComparison } = await import('@/lib/api/algorithm-comparison')
    expect(typeof getAlgorithmComparison).toBe('function')
  })
})

describe('compliance API functions', () => {
  afterEach(() => vi.restoreAllMocks())

  it('exports getComplianceReport function', async () => {
    const { getComplianceReport } = await import('@/lib/api/compliance')
    expect(typeof getComplianceReport).toBe('function')
  })

  it('exports getComplianceChecklist function', async () => {
    const { getComplianceChecklist } = await import('@/lib/api/compliance')
    expect(typeof getComplianceChecklist).toBe('function')
  })
})

// ── confidence-intervals API functions ─────────────────────────────────

describe('confidence-intervals API functions', () => {
  afterEach(() => vi.restoreAllMocks())

  it('exports computeConfidenceIntervals function', async () => {
    const { computeConfidenceIntervals } = await import(
      '@/lib/api/confidence-intervals'
    )
    expect(typeof computeConfidenceIntervals).toBe('function')
  })

  it('exports getSupportedAlgorithms function', async () => {
    const { getSupportedAlgorithms } = await import(
      '@/lib/api/confidence-intervals'
    )
    expect(typeof getSupportedAlgorithms).toBe('function')
  })

  it('exports extractCiArrays function', async () => {
    const { extractCiArrays } = await import('@/lib/api/confidence-intervals')
    expect(typeof extractCiArrays).toBe('function')
  })

  it('exports formatConfidenceMetric function', async () => {
    const { formatConfidenceMetric } = await import(
      '@/lib/api/confidence-intervals'
    )
    expect(typeof formatConfidenceMetric).toBe('function')
  })
})

// ── extractCiArrays (pure function) ────────────────────────────────────

describe('extractCiArrays', () => {
  const makeBand = (hour: number, lower: number, upper: number) =>
    ({
      hour,
      battery_charge_kw: { mean: 0, std: 0, ci_lower: 0, ci_upper: 0, n_runs: 3 },
      battery_discharge_kw: { mean: 0, std: 0, ci_lower: 0, ci_upper: 0, n_runs: 3 },
      grid_import_kw: { mean: 5, std: 1, ci_lower: lower, ci_upper: upper, n_runs: 3 },
      grid_export_kw: { mean: 0, std: 0, ci_lower: 0, ci_upper: 0, n_runs: 3 },
      battery_soc: { mean: 0.5, std: 0.1, ci_lower: 0.3, ci_upper: 0.7, n_runs: 3 },
    }) satisfies HourlyConfidenceBand

  it('extracts ci_upper and ci_lower arrays for grid_import_kw', () => {
    const bands = [makeBand(0, 3, 7), makeBand(1, 4, 6), makeBand(2, 2, 8)]

    const result = extractCiArrays(bands, 'grid_import_kw')

    expect(result.ci_upper).toEqual([7, 6, 8])
    expect(result.ci_lower).toEqual([3, 4, 2])
  })

  it('extracts ci arrays for battery_soc', () => {
    const bands = [makeBand(0, 0.3, 0.7)]

    const result = extractCiArrays(bands, 'battery_soc')

    expect(result.ci_upper).toEqual([0.7])
    expect(result.ci_lower).toEqual([0.3])
  })

  it('returns empty arrays for empty bands', () => {
    const result = extractCiArrays([], 'grid_import_kw')

    expect(result.ci_upper).toEqual([])
    expect(result.ci_lower).toEqual([])
  })
})

// ── formatConfidenceMetric (pure function) ─────────────────────────────

describe('formatConfidenceMetric', () => {
  it('formats metric with unit', () => {
    const result = formatConfidenceMetric(
      { mean: 120.5, std: 5.2, ci_lower: 110.3, ci_upper: 130.7, n_runs: 3 },
      'EUR',
    )

    expect(result).toBe('120.50 ± 5.20 EUR [110.3, 130.7]')
  })

  it('formats metric with zero std', () => {
    const result = formatConfidenceMetric(
      { mean: 100.0, std: 0.0, ci_lower: 100.0, ci_upper: 100.0, n_runs: 1 },
      'kWh',
    )

    expect(result).toBe('100.00 ± 0.00 kWh [100.0, 100.0]')
  })

  it('formats percentage metric', () => {
    const result = formatConfidenceMetric(
      { mean: 75.3, std: 2.1, ci_lower: 71.2, ci_upper: 79.4, n_runs: 3 },
      '%',
    )

    expect(result).toBe('75.30 ± 2.10 % [71.2, 79.4]')
  })
})
