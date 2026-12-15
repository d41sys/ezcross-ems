import { afterEach, describe, expect, it, vi } from 'vitest'

import { ApiError } from '@/lib/api/core'
import {
  evaluateChallengers,
  getTaskLeaderboard,
  promoteCandidate,
  updateChampionPolicy,
  type ChampionPolicy,
  type EvaluateChallengersResponse,
  type TaskLeaderboardResponse,
} from '@/lib/api/champion-challenger'

function makeJsonResponse(body: unknown, status = 200, statusText = 'OK'): Response {
  return new Response(JSON.stringify(body), {
    status,
    statusText,
    headers: { 'Content-Type': 'application/json' },
  })
}

function stubFetchWith(response: Response): ReturnType<typeof vi.fn> {
  const mockFetch = vi.fn().mockResolvedValue(response)
  vi.stubGlobal('fetch', mockFetch)
  return mockFetch
}

const samplePolicy: ChampionPolicy = {
  id: 1,
  forecast_task_id: 42,
  primary_metric: 'smape',
  min_improvement_pct: 2.0,
  auto_promote_enabled: true,
  retrain_cron: '0 2 * * *',
  champion_experiment_id: 101,
  champion_algorithm: 'lightgbm',
  champion_metric_value: 6.4,
  last_evaluated_at: '2026-12-01T02:00:00Z',
  created_at: '2026-11-01T00:00:00Z',
  updated_at: '2026-12-01T02:00:00Z',
}

const sampleLeaderboard: TaskLeaderboardResponse = {
  forecast_task_id: 42,
  forecast_task_name: 'Campus Electric Demand',
  forecast_type: 'electric_demand',
  higher_is_better: false,
  policy: samplePolicy,
  leaderboard: [
    {
      rank: 1,
      experiment_id: 101,
      experiment_name: 'Campus Electric Demand - LightGBM',
      algorithm: 'lightgbm',
      primary_metric: 'smape',
      primary_metric_value: 6.4,
      metrics: {
        smape: 6.4,
        mae: 12.1,
        rmse: 17.8,
        r2: 0.92,
        pinball: 4.3,
        crps: null,
      },
      delta_vs_champion: 0,
      improvement_pct_vs_champion: 0,
      beats_threshold: false,
      role: 'champion',
      completed_at: '2026-12-01T01:55:00Z',
    },
  ],
  promotion_history: [
    {
      id: 9,
      forecast_task_id: 42,
      trigger: 'auto_evaluate',
      previous_algorithm: 'ets',
      previous_experiment_id: 98,
      previous_metric_value: 8.0,
      new_algorithm: 'lightgbm',
      new_experiment_id: 101,
      new_metric_value: 6.4,
      metric_name: 'smape',
      improvement_pct: 20.0,
      reason: "Challenger 'lightgbm' beat champion 'ets' by 20.00% on smape.",
      created_at: '2026-12-01T02:00:00Z',
    },
  ],
}

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('champion-challenger API client', () => {
  it('fetches task leaderboard with bearer auth', async () => {
    const mockFetch = stubFetchWith(makeJsonResponse(sampleLeaderboard))

    const res = await getTaskLeaderboard(42, 'tok-abc')

    expect(res).toEqual(sampleLeaderboard)
    const [url, init] = mockFetch.mock.calls[0] as [string, RequestInit]
    expect(url).toContain('/api/v1/forecasting/tasks/42/leaderboard')
    expect((init.headers as Record<string, string>).Authorization).toBe('Bearer tok-abc')
  })

  it('updates champion policy via PUT', async () => {
    const updated: ChampionPolicy = {
      ...samplePolicy,
      primary_metric: 'r2',
      min_improvement_pct: 3.5,
      auto_promote_enabled: false,
      retrain_cron: '0 4 * * 1',
    }
    const mockFetch = stubFetchWith(makeJsonResponse(updated))

    const res = await updateChampionPolicy(
      42,
      {
        primary_metric: 'r2',
        min_improvement_pct: 3.5,
        auto_promote_enabled: false,
        retrain_cron: '0 4 * * 1',
      },
      'tok-put',
    )

    expect(res).toEqual(updated)
    const [url, init] = mockFetch.mock.calls[0] as [string, RequestInit]
    expect(url).toContain('/api/v1/forecasting/tasks/42/champion-policy')
    expect(init.method).toBe('PUT')
    expect(JSON.parse(String(init.body))).toEqual({
      primary_metric: 'r2',
      min_improvement_pct: 3.5,
      auto_promote_enabled: false,
      retrain_cron: '0 4 * * 1',
    })
  })

  it('evaluates challengers via POST', async () => {
    const payload: EvaluateChallengersResponse = {
      promoted: true,
      reason: 'Promoted lightgbm',
      promotion_event: sampleLeaderboard.promotion_history[0],
      leaderboard: sampleLeaderboard,
    }
    const mockFetch = stubFetchWith(makeJsonResponse(payload))

    const res = await evaluateChallengers(42, 'tok-eval')

    expect(res.promoted).toBe(true)
    const [url, init] = mockFetch.mock.calls[0] as [string, RequestInit]
    expect(url).toContain('/api/v1/forecasting/tasks/42/evaluate-challengers')
    expect(init.method).toBe('POST')
  })

  it('manually promotes or rolls back a candidate via POST', async () => {
    const payload: EvaluateChallengersResponse = {
      promoted: true,
      reason: 'Rollback to ets',
      promotion_event: {
        ...sampleLeaderboard.promotion_history[0],
        trigger: 'rollback',
        new_algorithm: 'ets',
        new_experiment_id: 98,
      },
      leaderboard: sampleLeaderboard,
    }
    const mockFetch = stubFetchWith(makeJsonResponse(payload))

    const res = await promoteCandidate(
      42,
      {
        experiment_id: 98,
        algorithm: 'ets',
        reason: 'Rollback to ets',
        trigger: 'rollback',
      },
      'tok-promo',
    )

    expect(res.promotion_event?.trigger).toBe('rollback')
    const [url, init] = mockFetch.mock.calls[0] as [string, RequestInit]
    expect(url).toContain('/api/v1/forecasting/tasks/42/promote')
    expect(init.method).toBe('POST')
    expect(JSON.parse(String(init.body))).toEqual({
      experiment_id: 98,
      algorithm: 'ets',
      reason: 'Rollback to ets',
      trigger: 'rollback',
    })
  })

  it('throws ApiError on backend 422 validation failures', async () => {
    stubFetchWith(makeJsonResponse({ detail: "Invalid cron expression: 'bad'" }, 422))

    await expect(
      updateChampionPolicy(42, { retrain_cron: 'bad' }, 'tok'),
    ).rejects.toThrowError(ApiError)
  })
})
