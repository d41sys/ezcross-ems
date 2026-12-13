import { afterEach, describe, expect, it, vi } from 'vitest'

import { ApiError } from '@/lib/api/core'
import {
  buildStudyManifest,
  createSampleIntradayRedispatchRequest,
  createSampleRollingHorizonRequest,
  runIntradayRedispatchStudy,
  runRollingHorizonStudy,
} from '@/lib/api/dispatch-studies'

function makeJsonResponse(body: unknown, status = 200, statusText = 'OK'): Response {
  return new Response(JSON.stringify(body), {
    status,
    statusText,
    headers: { 'Content-Type': 'application/json' },
  })
}

describe('dispatch-studies API client', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('POSTs rolling-horizon study with bearer token and JSON body', async () => {
    const mockFetch = vi.fn().mockResolvedValue(
      makeJsonResponse({
        data_source: 'sample_preset',
        baseline_label: 'uncontrolled_baseline',
        environment_id: null,
        simulation_id: null,
        hydration_notes: [],
        horizon_steps: 24,
        timestep_minutes: 60,
        lookahead_steps: 4,
        series: {
          net_grid_kw: [],
          bess_power_kw: [],
          soc: [],
          pv_curtailment_kw: [],
          deviation_kw: [],
          baseline_net_grid_kw: [],
          baseline_deviation_kw: [],
        },
        summary: { zero_export_violations: 0 },
        scorecard: { revenue_streams: { streams_separated: true } },
        algorithm_params: {
          lookahead_steps: 4,
          bess: { capacity_kwh: 160 },
          grid_import_limit_kw: 55,
          grid_export_limit_kw: 0,
          co2_kg_per_kwh: 0.25,
        },
        manifest: { study_fingerprint_sha256: 'a'.repeat(64) },
      }),
    )
    vi.stubGlobal('fetch', mockFetch)

    const req = createSampleRollingHorizonRequest()
    expect(req.is_sample_preset).toBe(true)
    expect(req.committed_schedule_kw).toHaveLength(24)
    expect(req.bess?.min_soc).toBeGreaterThanOrEqual(0)
    expect(req.bess?.max_soc).toBeLessThanOrEqual(1)

    const res = await runRollingHorizonStudy('jwt-token-1', req)
    expect(res.data_source).toBe('sample_preset')
    expect(res.manifest.study_fingerprint_sha256).toHaveLength(64)

    const [url, init] = mockFetch.mock.calls[0] as [string, RequestInit]
    expect(url).toContain('/dispatch-studies/rolling-horizon')
    expect(init.method).toBe('POST')
    expect((init.headers as Record<string, string>).Authorization).toBe('Bearer jwt-token-1')
  })

  it('POSTs intraday-redispatch study with kWh BESS SoC bounds and order-book probe', async () => {
    const mockFetch = vi.fn().mockResolvedValue(
      makeJsonResponse({
        data_source: 'sample_preset',
        environment_id: null,
        simulation_id: null,
        hydration_notes: [],
        horizon_steps: 24,
        dt_hours: 1,
        stage1_day_ahead: {},
        stage2_intraday: {},
        stage3_realtime: {},
        benchmarks: {},
        deltas: { id_rt_vs_hold_da_savings_eur: 14.2 },
        total_cost_eur: 120.5,
        da_cost_eur: 100.0,
        id_trade_cost_eur: 10.0,
        id_fee_eur: 0.5,
        brp_imbalance_cost_eur: 9.0,
        degradation_cost_eur: 1.0,
        voll_cost_eur: 0.0,
        order_book_clearing: { filled_buy_kw: 15 },
      }),
    )
    vi.stubGlobal('fetch', mockFetch)

    const req = createSampleIntradayRedispatchRequest()
    expect(req.bess?.soc_min_kwh).toBe(16)
    expect(req.bess?.soc_max_kwh).toBe(144)
    expect(req.bess?.soc_init_kwh).toBe(80)

    const res = await runIntradayRedispatchStudy('jwt-token-2', req)
    expect(res.deltas.id_rt_vs_hold_da_savings_eur).toBe(14.2)

    const [url, init] = mockFetch.mock.calls[0] as [string, RequestInit]
    expect(url).toContain('/dispatch-studies/intraday-redispatch')
    expect(init.method).toBe('POST')
    expect((init.headers as Record<string, string>).Authorization).toBe('Bearer jwt-token-2')
  })

  it('POSTs study-manifest and propagates ApiError on 404/422', async () => {
    const mockFetch = vi
      .fn()
      .mockResolvedValueOnce(
        makeJsonResponse({
          manifest_version: '1.0.0',
          site_hash: 'b'.repeat(64),
          dataset_version: 'v1',
          dataset_hash: 'c'.repeat(64),
          algorithm_id: 'rolling_horizon_dispatch_v1',
          algorithm_params_hash: 'd'.repeat(64),
          baseline_id: 'uncontrolled_baseline',
          seed: 42,
          horizon_steps: 24,
          timestep_minutes: 60,
          study_fingerprint_sha256: 'e'.repeat(64),
        }),
      )
      .mockResolvedValueOnce(
        makeJsonResponse({ detail: 'Environment not found' }, 404, 'Not Found'),
      )
    vi.stubGlobal('fetch', mockFetch)

    const ok = await buildStudyManifest('jwt-token-3', {
      environment_id: 5,
      dataset_version: 'v1',
      dataset_hash: 'c'.repeat(64),
      algorithm_id: 'rolling_horizon_dispatch_v1',
      baseline_id: 'uncontrolled_baseline',
      seed: 42,
      horizon_steps: 24,
      timestep_minutes: 60,
    })
    expect(ok.study_fingerprint_sha256).toBe('e'.repeat(64))

    await expect(
      buildStudyManifest('jwt-token-3', {
        environment_id: 999999,
        dataset_version: 'v1',
        dataset_hash: 'c'.repeat(64),
        algorithm_id: 'rolling_horizon_dispatch_v1',
        baseline_id: 'uncontrolled_baseline',
        seed: 42,
        horizon_steps: 24,
        timestep_minutes: 60,
      }),
    ).rejects.toBeInstanceOf(ApiError)
  })
})
