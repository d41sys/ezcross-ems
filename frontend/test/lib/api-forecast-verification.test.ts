import { afterEach, describe, expect, it, vi } from 'vitest'

import { ApiError } from '@/lib/api/core'
import {
  runConformalMintReconciliation,
  runCoverageBacktest,
  runDieboldMarianoTest,
  runMultivariateForecastScore,
} from '@/lib/api/forecast-verification'

function makeOkResponse(body: unknown, status = 200): Response {
  return {
    ok: true,
    status,
    statusText: 'OK',
    json: () => Promise.resolve(body),
  } as unknown as Response
}

function makeErrorResponse(status: number, detail: string): Response {
  return {
    ok: false,
    status,
    statusText: 'Error',
    json: () => Promise.resolve({ detail }),
  } as unknown as Response
}

describe('forecast-verification API client', () => {
  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('POSTs multivariate-score with bearer token and JSON body', async () => {
    const mockFetch = vi.fn().mockResolvedValue(
      makeOkResponse({
        n_cases: 1,
        dimension: 2,
        ensemble_size: 2,
        variogram_order_p: 0.5,
        candidate: {
          mean_energy_score: 0.4,
          mean_variogram_score: 0.2,
          per_case_energy_scores: [0.4],
          per_case_variogram_scores: [0.2],
        },
        baseline: null,
        baseline_delta: null,
        data_source: 'user_supplied',
      }),
    )
    vi.stubGlobal('fetch', mockFetch)

    const res = await runMultivariateForecastScore(
      {
        actuals: [[1.0, 2.0]],
        candidate_ensembles: [[[0.9, 1.9], [1.1, 2.1]]],
        variogram_order_p: 0.5,
      },
      'jwt-token-123',
    )

    expect(res.candidate.mean_energy_score).toBe(0.4)
    expect(mockFetch).toHaveBeenCalledTimes(1)
    const [url, init] = mockFetch.mock.calls[0] as [string, RequestInit]
    expect(url).toContain('/api/v1/forecast-verification/multivariate-score')
    expect(init.method).toBe('POST')
    expect((init.headers as Record<string, string>).Authorization).toBe(
      'Bearer jwt-token-123',
    )
  })

  it('POSTs coverage-backtest and propagates ApiError on 404/422', async () => {
    const mockFetch = vi
      .fn()
      .mockResolvedValueOnce(
        makeOkResponse({
          n_samples: 10,
          passes_uc: true,
          passes_ind: true,
          passes_cc: true,
        }),
      )
      .mockResolvedValueOnce(makeErrorResponse(404, 'Experiment 999 not found'))
    vi.stubGlobal('fetch', mockFetch)

    const ok = await runCoverageBacktest({ experiment_id: 5, alpha: 0.1 }, 'tok')
    expect(ok.passes_cc).toBe(true)

    await expect(
      runCoverageBacktest({ experiment_id: 999, alpha: 0.1 }, 'tok'),
    ).rejects.toBeInstanceOf(ApiError)
  })

  it('POSTs diebold-mariano and conformal-mint endpoints cleanly', async () => {
    const mockFetch = vi
      .fn()
      .mockResolvedValueOnce(
        makeOkResponse({
          modified_dm_stat: -3.2,
          p_value: 0.004,
          statistically_significant: true,
          winner: 'candidate',
        }),
      )
      .mockResolvedValueOnce(
        makeOkResponse({
          coherence: { is_coherent: true, base_max_incoherence: 1.2, reconciled_max_incoherence: 0.0 },
          non_negative_violations_conformal: 0,
        }),
      )
    vi.stubGlobal('fetch', mockFetch)

    const dm = await runDieboldMarianoTest(
      { candidate_losses: [1, 2], baseline_losses: [3, 4], horizon: 1 },
      'tok-a',
    )
    expect(dm.winner).toBe('candidate')

    const cm = await runConformalMintReconciliation(
      {
        hierarchy: { children: { Total: ['A', 'B'] } },
        calibration_base_forecasts: Array.from({ length: 10 }, () => [2, 1, 1]),
        calibration_actuals: Array.from({ length: 10 }, () => [2, 1, 1]),
        test_base_forecasts: [[2, 1, 1]],
      },
      'tok-b',
    )
    expect(cm.coherence.is_coherent).toBe(true)
    expect(cm.non_negative_violations_conformal).toBe(0)
  })
})
