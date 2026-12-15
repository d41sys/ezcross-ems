import { afterEach, describe, expect, it, vi } from 'vitest'

import { ApiError } from '@/lib/api/core'
import {
  buildSampleGridCodeRequest,
  buildSampleOltcVvoRequest,
  buildSampleThreePhaseRequest,
  runGridCodeCompliance,
  runOltcVvo,
  runThreePhaseUnbalanced,
} from '@/lib/api/grid-code-vvo'

function makeOkResponse(body: unknown): Response {
  return {
    ok: true,
    status: 200,
    statusText: 'OK',
    json: () => Promise.resolve(body),
  } as unknown as Response
}

function makeErrorResponse(status: number, body: unknown): Response {
  return {
    ok: false,
    status,
    statusText: 'Error',
    json: () => Promise.resolve(body),
  } as unknown as Response
}

afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

describe('grid-code-vvo API client & sample presets', () => {
  it('posts 3-phase unbalanced payload with exact sequence impedance keys and Bearer token', async () => {
    const mockFetch = vi.fn().mockResolvedValue(
      makeOkResponse({
        mode: 'snapshot',
        baseline: { converged: true },
        balanced: { converged: true },
        comparison: {
          baseline_en_50160_compliant: false,
          balanced_en_50160_compliant: true,
          en_50160_compliance_rescued: true,
        },
        hydrated_from_environment: null,
      }),
    )
    vi.stubGlobal('fetch', mockFetch)

    const payload = buildSampleThreePhaseRequest({ environmentId: 12 })
    expect(payload.branches[0]).toMatchObject({
      r1_ohm_per_km: expect.any(Number),
      x1_ohm_per_km: expect.any(Number),
      r0_ohm_per_km: expect.any(Number),
      x0_ohm_per_km: expect.any(Number),
      length_km: expect.any(Number),
    })

    const res = await runThreePhaseUnbalanced('tok-123', payload)
    expect(res.mode).toBe('snapshot')
    expect(res.comparison?.en_50160_compliance_rescued).toBe(true)

    const [url, init] = mockFetch.mock.calls[0] as [string, RequestInit]
    expect(url).toBe('/api/v1/grid-code-vvo/three-phase-unbalanced')
    expect(init.method).toBe('POST')
    expect((init.headers as Record<string, string>).Authorization).toBe('Bearer tok-123')
  })

  it('posts OLTC VVO payload with bus id and p0_kw / q0_kvar load keys', async () => {
    const mockFetch = vi.fn().mockResolvedValue(
      makeOkResponse({
        horizon_steps: 24,
        dt_hours: 1.0,
        tap_grid: [-6, 0, 6],
        tap_positions: [0],
        tap_changes: [0],
        total_tap_operations: 0,
        max_daily_tap_operations: 0,
        optimized: { total_cost_eur: 100.0, total_load_kwh: 500.0 },
        baseline: { total_cost_eur: 110.0, total_load_kwh: 505.0 },
        passive_baseline: { total_cost_eur: 120.0, total_load_kwh: 510.0 },
        comparison: { cost_savings_eur: 10.0 },
        timeseries: [],
        hydrated_from_environment: null,
      }),
    )
    vi.stubGlobal('fetch', mockFetch)

    const payload = buildSampleOltcVvoRequest()
    expect(payload.network.buses[0]).toMatchObject({ id: 'B0', is_slack: true })
    expect(payload.timesteps[0].loads.B1).toMatchObject({
      p0_kw: expect.any(Number),
      q0_kvar: expect.any(Number),
    })

    const res = await runOltcVvo('tok-oltc', payload)
    expect(res.horizon_steps).toBe(24)

    const [url, init] = mockFetch.mock.calls[0] as [string, RequestInit]
    expect(url).toBe('/api/v1/grid-code-vvo/oltc-vvo')
    expect(init.method).toBe('POST')
    expect((init.headers as Record<string, string>).Authorization).toBe('Bearer tok-oltc')
  })

  it('posts grid-code compliance payload with nested inverter/feeder/transformer and propagates ApiError', async () => {
    const payload = buildSampleGridCodeRequest({ zeroExport: true })
    expect(payload.inverter.s_rated_kva).toBeGreaterThan(0)
    expect(payload.feeder.export_limit_kw).toBe(0)
    expect(payload.transformer.s_rated_kva).toBeGreaterThan(0)

    const mockFetch = vi
      .fn()
      .mockResolvedValueOnce(
        makeOkResponse({
          verdict: 'FAIL',
          reasons: ['Export limit exceeded'],
          export_limit_violations: 4,
          hydrated_from_environment: null,
        }),
      )
      .mockResolvedValueOnce(makeErrorResponse(404, { detail: 'Environment 999 not found' }))
    vi.stubGlobal('fetch', mockFetch)

    const okRes = await runGridCodeCompliance('tok-gc', payload)
    expect(okRes.verdict).toBe('FAIL')
    expect(okRes.export_limit_violations).toBe(4)

    await expect(runGridCodeCompliance('tok-gc', payload)).rejects.toThrow(ApiError)
  })
})
