import { beforeEach, describe, expect, it, vi } from 'vitest'

const apiFetchMock = vi.hoisted(() => vi.fn())

vi.mock('@/lib/api/core', () => ({
  apiFetch: apiFetchMock,
  apiFetchBlob: vi.fn(),
}))

import {
  computeBaselineDelta,
  evaluateScheduleImbalance,
  getScenarioStrategies,
  getStrategySimulations,
  runGridLimitComparison,
} from '@/lib/api/baseline-delta'

describe('baseline-delta & grid-limits API client', () => {
  beforeEach(() => {
    apiFetchMock.mockReset()
  })

  it('posts baseline-delta comparison payload with auth token', async () => {
    const mockResponse = {
      baseline_simulation_id: 10,
      candidate_simulation_id: 11,
      baseline_algorithm: 'rule_based',
      candidate_algorithm: 'milp',
      metrics: {
        total_cost_eur: { baseline: 100, candidate: 80, delta_abs: -20, delta_pct: -20 },
      },
      summary: {
        cost_savings_eur: 20,
        cost_savings_pct: 20,
        peak_reduction_kw: 4,
        peak_reduction_pct: 20,
        co2_reduction_kg: 12,
        co2_reduction_pct: 15,
        self_sufficiency_delta_pp: 8,
        self_consumption_delta_pp: 5,
      },
      imbalance: null,
    }
    apiFetchMock.mockResolvedValue(mockResponse)

    const result = await computeBaselineDelta('tok-123', {
      baseline_simulation_id: 10,
      candidate_simulation_id: 11,
      imbalance_short_price_eur_mwh: 120,
      imbalance_long_price_eur_mwh: 40,
    })

    expect(apiFetchMock).toHaveBeenCalledWith('/kpi/baseline-delta', {
      method: 'POST',
      token: 'tok-123',
      body: JSON.stringify({
        baseline_simulation_id: 10,
        candidate_simulation_id: 11,
        imbalance_short_price_eur_mwh: 120,
        imbalance_long_price_eur_mwh: 40,
      }),
    })
    expect(result.summary.cost_savings_eur).toBe(20)
  })

  it('posts schedule imbalance evaluation payload', async () => {
    const mockResponse = {
      horizon_steps: 2,
      timestep_minutes: 60,
      dt_hours: 1,
      deviation_kw: [2, -2],
      positive_imbalance_kwh: 2,
      negative_imbalance_kwh: 2,
      total_imbalance_volume_kwh: 4,
      net_imbalance_kwh: 0,
      imbalance_cost_eur: 0.24,
      imbalance_revenue_eur: 0.08,
      net_imbalance_settlement_eur: 0.16,
      schedule_adherence_pct: 80,
      intervals_within_tolerance_pct: 0,
      max_abs_deviation_kw: 2,
      intervals: [],
    }
    apiFetchMock.mockResolvedValue(mockResponse)

    const result = await evaluateScheduleImbalance('tok-456', {
      committed_schedule_kw: [10, 10],
      actual_net_grid_kw: [12, 8],
      imbalance_short_price_eur_mwh: 120,
      imbalance_long_price_eur_mwh: 40,
    })

    expect(apiFetchMock).toHaveBeenCalledWith('/kpi/schedule-imbalance', {
      method: 'POST',
      token: 'tok-456',
      body: JSON.stringify({
        committed_schedule_kw: [10, 10],
        actual_net_grid_kw: [12, 8],
        imbalance_short_price_eur_mwh: 120,
        imbalance_long_price_eur_mwh: 40,
      }),
    })
    expect(result.net_imbalance_settlement_eur).toBe(0.16)
  })

  it('posts grid-limit comparison request to /algorithm-comparison/run', async () => {
    apiFetchMock.mockResolvedValue({
      algorithms: [],
      problem_summary: { horizon_hours: 24, num_assets: 1, grid_limit_kw: 25 },
    })

    await runGridLimitComparison('tok-789', {
      algorithm_names: ['rule_based', 'milp', 'mpc'],
      environment_id: 5,
      horizon_hours: 24,
      pv_forecast_p50: Array(24).fill(5),
      demand_forecast: Array(24).fill(4),
      grid_limit_kw: 25,
      zero_export_hours: [11, 12, 13, 14],
    })

    expect(apiFetchMock).toHaveBeenCalledWith(
      '/algorithm-comparison/run',
      expect.objectContaining({
        method: 'POST',
        token: 'tok-789',
      }),
    )
  })

  it('fetches scenario strategies and strategy simulations with no-store', async () => {
    apiFetchMock.mockResolvedValue([])

    await getScenarioStrategies('tok-1', 7)
    expect(apiFetchMock).toHaveBeenCalledWith('/scenarios/7/strategies', {
      token: 'tok-1',
      cache: 'no-store',
    })

    await getStrategySimulations('tok-1', 12)
    expect(apiFetchMock).toHaveBeenCalledWith('/strategies/12/simulations', {
      token: 'tok-1',
      cache: 'no-store',
    })
  })
})
