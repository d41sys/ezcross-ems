import { afterEach, describe, expect, it, vi } from 'vitest'

import { ApiError } from '@/lib/api/core'
import {
  calibrateLoadPvAci,
  reconcileHierarchicalForecasts,
  runRegimeShiftBacktest,
  type HierarchicalReconciliationResponse,
  type LoadPvAciResponse,
  type RegimeShiftBacktestResponse,
} from '@/lib/api/conformal-calibration'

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

function getCall(mockFetch: ReturnType<typeof vi.fn>, index = 0): {
  url: string
  init: RequestInit
  headers: Record<string, string>
} {
  const call = mockFetch.mock.calls[index]
  expect(call).toBeDefined()
  const [url, init] = call as [string, RequestInit]
  return {
    url,
    init,
    headers: (init.headers ?? {}) as Record<string, string>,
  }
}

const sampleAciResponse: LoadPvAciResponse = {
  series_kind: 'pv',
  alpha: 0.1,
  nominal_coverage: 0.9,
  n_total_steps: 48,
  calibration_window: 24,
  enbpi_window: 12,
  evaluation_steps: 24,
  evaluation_indices: [24, 25],
  actual_kw: [0, 12.5],
  clear_sky_kw: [0, 18.0],
  strategies: {
    static_split: {
      strategy: 'static_split',
      metrics: {
        picp: 0.85,
        nominal_coverage: 0.9,
        ace: -0.05,
        abs_ace: 0.05,
        winkler_score: 4.2,
        mean_width_kw: 3.0,
        pinaw: 0.18,
        mean_pinball_loss: 0.42,
        crps: 0.35,
        quantile_crossings_count: 0,
        inverted_interval_count: 0,
        n_samples: 24,
        miss_count: 3,
        max_miss_streak: 2,
        conservative_reserve_headroom_kw: 1.5,
        imbalance_exposure_eur: 1.8,
        mean_alpha_t: 0.1,
        drift_boost_steps: 0,
      },
      series: {
        lower_kw: [0, 11.0],
        point_kw: [0, 12.5],
        upper_kw: [0, 14.0],
        width_kw: [0, 3.0],
        covered: [true, true],
        alpha_t: [0.1, 0.1],
        rolling_picp: [1.0, 1.0],
        psi_trace: [0.0, 0.0],
        drift_verdict_trace: ['stable', 'stable'],
      },
    },
  },
  deltas: {
    abs_ace_reduction: 0.03,
    winkler_reduction: 0.7,
    winkler_reduction_pct: 16.6,
    pinaw_delta: -0.01,
    max_miss_streak_reduction: 1,
    conservative_reserve_headroom_kw_delta: 0.1,
    imbalance_exposure_eur_delta: -0.5,
    imbalance_exposure_saved_eur: 0.5,
  },
  deltas_by_strategy: {},
  physics_audit: {
    nighttime_steps_count: 10,
    nighttime_zero_collapse_ok: true,
    clear_sky_ceiling_ok: true,
    non_negative_ok: true,
    quantile_crossings_count: 0,
  },
  residual_drift_summary: {
    psi: 0.14,
    verdict: 'warning',
    reference_count: 14,
    current_count: 14,
  },
  hydrated_from_experiment: null,
}

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('conformal-calibration API client', () => {
  it('posts load/PV online ACI payload with bearer token', async () => {
    const mockFetch = stubFetchWith(makeJsonResponse(sampleAciResponse))

    const payload = {
      series_kind: 'pv' as const,
      actual_kw: Array.from({ length: 24 }, () => 10),
      point_forecast_kw: Array.from({ length: 24 }, () => 9.5),
      clear_sky_kw: Array.from({ length: 24 }, () => 20),
      alpha: 0.1,
      calibration_window: 12,
    }
    const result = await calibrateLoadPvAci(payload, 'tok-aci-123')

    expect(result.physics_audit.nighttime_zero_collapse_ok).toBe(true)
    const { url, init, headers } = getCall(mockFetch)
    expect(url).toContain('/api/v1/conformal-calibration/load-pv-aci')
    expect(init.method).toBe('POST')
    expect(headers.Authorization).toBe('Bearer tok-aci-123')
    expect(JSON.parse(String(init.body))).toEqual(payload)
  })

  it('posts regime-shift backtest payload including optional experiment_id', async () => {
    const backtestResponse: RegimeShiftBacktestResponse = {
      ...sampleAciResponse,
      hydrated_from_experiment: {
        id: 17,
        name: 'Befo Load Experiment',
        rows_extracted: 72,
        total_rows: 72,
      },
      shift_config: {
        shift_step: 48,
        shift_eval_offset: 24,
        variance_multiplier: 3.0,
        bias_shift_kw: 5.0,
        recovery_tolerance: 0.05,
        recovery_window: 12,
        post_shift_steps: 24,
      },
      post_shift: {},
      post_shift_deltas: {
        post_shift_abs_ace_reduction: 0.12,
        post_shift_winkler_reduction: 2.1,
        post_shift_winkler_reduction_pct: 25.0,
        post_shift_imbalance_saved_eur: 4.2,
        candidate_recovery_latency_steps: 10,
        baseline_recovery_latency_steps: null,
      },
      post_shift_deltas_by_strategy: {},
    }
    const mockFetch = stubFetchWith(makeJsonResponse(backtestResponse))

    const result = await runRegimeShiftBacktest(
      {
        series_kind: 'load',
        experiment_id: 17,
        variance_multiplier: 3.0,
        bias_shift_kw: 5.0,
      },
      'tok-shift-456',
    )

    expect(result.hydrated_from_experiment?.id).toBe(17)
    expect(result.post_shift_deltas.post_shift_winkler_reduction).toBe(2.1)
    const { url, init, headers } = getCall(mockFetch)
    expect(url).toContain('/api/v1/conformal-calibration/regime-shift-backtest')
    expect(init.method).toBe('POST')
    expect(headers.Authorization).toBe('Bearer tok-shift-456')
  })

  it('posts hierarchical reconciliation payload and surfaces ApiError on 422', async () => {
    const hierResponse: HierarchicalReconciliationResponse = {
      method: 'mint_shrink',
      n_total: 3,
      n_aggregate: 1,
      n_bottom: 2,
      n_horizons: 2,
      series_names: ['district', 'b1', 'b2'],
      aggregate_names: ['district'],
      bottom_names: ['b1', 'b2'],
      base_by_series: { district: [12, 14], b1: [5, 6], b2: [6, 7] },
      reconciled_forecasts: [
        [11.5, 5.25, 6.25],
        [13.5, 6.25, 7.25],
      ],
      reconciled_by_series: { district: [11.5, 13.5], b1: [5.25, 6.25], b2: [6.25, 7.25] },
      reconciled_bottom: [
        [5.25, 6.25],
        [6.25, 7.25],
      ],
      shrinkage_intensity: 0.25,
      non_negative: true,
      non_negative_projected_horizons: 0,
      coherence: {
        base_max_incoherence: 1.0,
        reconciled_max_incoherence: 0.0,
        is_coherent: true,
      },
      unbiasedness: {
        is_unbiased: true,
        unbiasedness_error: 0.0,
        sps_error: 0.0,
        idempotence_error: 0.0,
      },
      reconciled_covariance: null,
      reconciled_std: null,
      reconciled_trace: null,
      prediction_intervals: null,
      reconciled_quantiles: null,
      evaluation: null,
      summing_matrix: null,
      projection_matrix: null,
      reconciliation_matrix: null,
    }
    const okFetch = stubFetchWith(makeJsonResponse(hierResponse))

    const res = await reconcileHierarchicalForecasts(
      {
        hierarchy: { children: { district: ['b1', 'b2'] } },
        method: 'mint_shrink',
        base_forecasts: { district: [12, 14], b1: [5, 6], b2: [6, 7] },
        non_negative: true,
      },
      'tok-hier-789',
    )
    expect(res.coherence.is_coherent).toBe(true)
    const { url } = getCall(okFetch)
    expect(url).toContain('/api/v1/conformal-calibration/hierarchical-reconciliation')

    stubFetchWith(
      makeJsonResponse(
        { detail: "confidence_levels and quantiles require 'residuals' (T >= 2) or 'base_covariance'" },
        422,
        'Unprocessable Content',
      ),
    )
    await expect(
      reconcileHierarchicalForecasts(
        {
          hierarchy: { children: { district: ['b1', 'b2'] } },
          base_forecasts: { district: [12, 14], b1: [5, 6], b2: [6, 7] },
          confidence_levels: [0.9],
        },
        'tok-hier-789',
      ),
    ).rejects.toBeInstanceOf(ApiError)
  })
})
