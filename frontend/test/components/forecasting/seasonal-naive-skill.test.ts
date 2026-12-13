import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { act, renderHook, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import {
  computeForecastMetrics,
  computeSeasonalNaiveBaseline,
  computeSkillScores,
  seasonalNaiveLabel,
  type ForecastPoint,
} from '@/components/forecasting/results/run-data'
import { useExperimentRun } from '@/components/forecasting/results/use-experiment-run'
import {
  getExperiment,
  getExperimentDrift,
  getExperimentResults,
  streamExperimentEvents,
  type Experiment,
} from '@/lib/api/experiments'
import type * as ExperimentsModule from '@/lib/api/experiments'
import { apiStream } from '@/lib/api/sse'

vi.mock('next-auth/react', () => ({
  useSession: () => ({ data: { user: { accessToken: 'test-token' } } }),
}))

vi.mock('@/lib/api/sse', () => ({
  apiStream: vi.fn(),
}))

vi.mock('@/lib/api/experiment-explanations', () => ({
  listExplanations: vi.fn().mockResolvedValue([]),
  triggerExplanation: vi.fn(),
}))

vi.mock('@/lib/api/experiments', async (importOriginal) => {
  const actual = await importOriginal<typeof ExperimentsModule>()
  return {
    ...actual,
    getExperiment: vi.fn(),
    getExperimentResults: vi.fn(),
    getExperimentDrift: vi.fn().mockResolvedValue(null),
  }
})

function makeHourlyPoints(count: number, actualFn: (i: number) => number, forecastOffset = 0): ForecastPoint[] {
  return Array.from({ length: count }, (_, i) => {
    const actual = actualFn(i)
    return {
      t: `D${Math.floor(i / 24) + 1} ${String(i % 24).padStart(2, '0')}:00`,
      day: Math.floor(i / 24) + 1,
      actual,
      forecasted: actual + forecastOffset,
    }
  })
}

const COMPLETED_EXPERIMENT: Experiment = {
  id: 77,
  name: 'Load Forecast',
  environmentId: 1,
  environmentName: 'Campus',
  engineId: 'ezcross',
  engineName: 'ezcross',
  service: 'forecasting',
  datasetId: 3,
  targetColumn: 'load_kw',
  baselineColumn: null,
  covariateColumns: [],
  algorithmIds: ['tide'],
  kpiIds: ['rmse', 'mae'],
  status: 'completed',
  progressPct: 100,
  logs: [],
  results: null,
  errorMessage: null,
  createdAt: '2026-06-01T00:00:00Z',
  completedAt: '2026-06-01T00:01:00Z',
  durationSec: 60,
  forecastHorizonDays: 2,
}

describe('Seasonal-naive baseline & skill score math', () => {
  it('returns null when fewer than 2 points exist', () => {
    expect(computeSeasonalNaiveBaseline([])).toBeNull()
    expect(computeSeasonalNaiveBaseline(makeHourlyPoints(1, () => 10))).toBeNull()
  })

  it('defaults to 24-step seasonal naive when >= 48 points exist and scores the trailing window', () => {
    // Day 1: 100 + h, Day 2: 110 + h -> 24h seasonal naive has constant error of 10 on all 24 tail points.
    const points = makeHourlyPoints(48, (i) => (i < 24 ? 100 + i : 110 + (i - 24)), 2)
    const baseline = computeSeasonalNaiveBaseline(points)

    expect(baseline).not.toBeNull()
    expect(baseline?.lagSteps).toBe(24)
    expect(baseline?.evaluatedPoints).toBe(24)
    expect(baseline?.metrics.rmse).toBeCloseTo(10, 6)
    expect(baseline?.metrics.mae).toBeCloseTo(10, 6)
    expect(seasonalNaiveLabel(baseline!.lagSteps)).toBe('vs 24h seasonal naive')

    const modelMetrics = computeForecastMetrics(points)
    const skill = computeSkillScores(modelMetrics, baseline!.metrics)

    // Model RMSE = 2, baseline RMSE = 10 -> skill = (1 - 2/10) * 100 = +80%
    expect(skill.rmseSkillPct).toBeCloseTo(80, 6)
    // Model MAE = 2, baseline MAE = 10 -> maeDelta = -8 (negative = better)
    expect(skill.maeDelta).toBeCloseTo(-8, 6)
    expect(skill.baselineRmse).toBeCloseTo(10, 6)
    expect(skill.baselineMae).toBeCloseTo(10, 6)
  })

  it('defaults to 1-step persistence when 2..47 points exist', () => {
    // Actual increases by +4 each step -> 1-step persistence error is 4 on all 11 tail steps.
    const points = makeHourlyPoints(12, (i) => 50 + i * 4, 6)
    const baseline = computeSeasonalNaiveBaseline(points)

    expect(baseline).not.toBeNull()
    expect(baseline?.lagSteps).toBe(1)
    expect(baseline?.evaluatedPoints).toBe(11)
    expect(baseline?.metrics.rmse).toBeCloseTo(4, 6)
    expect(seasonalNaiveLabel(baseline!.lagSteps)).toBe('vs 1-step persistence')

    const skill = computeSkillScores(computeForecastMetrics(points), baseline!.metrics)
    // Model RMSE = 6 vs baseline RMSE = 4 -> (1 - 6/4)*100 = -50% (worse than persistence)
    expect(skill.rmseSkillPct).toBeCloseTo(-50, 6)
    expect(skill.maeDelta).toBeCloseTo(2, 6)
  })

  it('returns null rmseSkillPct when baseline RMSE is near zero', () => {
    const skill = computeSkillScores({ rmse: 1.5, mae: 1.2 }, { rmse: 0, mae: 0 })
    expect(skill.rmseSkillPct).toBeNull()
    expect(skill.maeDelta).toBeCloseTo(1.2, 6)
  })
})

describe('streamExperimentEvents & useExperimentRun error hygiene', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    vi.mocked(getExperimentDrift).mockResolvedValue({
      accuracyTrend: [],
      psi: 0,
      driftVerdict: 'stable',
      message: 'No drift detected',
    })
  })

  it('has zero hardcoded /api/v1/ URLs in use-experiment-run.ts', () => {
    const src = readFileSync(
      resolve(__dirname, '../../../components/forecasting/results/use-experiment-run.ts'),
      'utf8',
    )
    expect(src).not.toContain('/api/v1/')
    expect(src).toContain('streamExperimentEvents')
  })

  it('delegates streamExperimentEvents to apiStream without double /api/v1 prefix', async () => {
    const emptyGen = (async function* () {})()
    vi.mocked(apiStream).mockResolvedValue(emptyGen)
    const abort = new AbortController()

    await streamExperimentEvents(42, 'jwt-token', abort.signal)

    expect(apiStream).toHaveBeenCalledWith('/experiments/42/stream', {
      token: 'jwt-token',
      signal: abort.signal,
    })
  })

  it('surfaces resultsError when getExperimentResults fails and recovers on retryResults()', async () => {
    vi.mocked(getExperiment).mockResolvedValue(COMPLETED_EXPERIMENT)
    vi.mocked(getExperimentResults)
      .mockRejectedValueOnce(new Error('503 Gateway Timeout'))
      .mockResolvedValueOnce({ metrics: { rmse: 1.2, mae: 0.9 }, forecastRows: [] })

    const { result } = renderHook(() => useExperimentRun(77))

    await waitFor(() => expect(result.current.resultsError).toBe('503 Gateway Timeout'))
    expect(result.current.results).toBeNull()

    act(() => {
      result.current.retryResults()
    })

    await waitFor(() => expect(result.current.resultsError).toBeNull())
    await waitFor(() => expect(result.current.results?.metrics.rmse).toBe(1.2))
    expect(getExperimentResults).toHaveBeenCalledTimes(2)
  })
})
