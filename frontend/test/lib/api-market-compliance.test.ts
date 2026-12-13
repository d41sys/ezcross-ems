import { afterEach, describe, expect, it, vi } from 'vitest'

import { ApiError } from '@/lib/api/core'
import {
  runMtu15MinImpact,
  runNcDrAudit,
  type Mtu15MinImpactResponse,
  type NcDrAuditResponse,
} from '@/lib/api/market-compliance'

function makeOkResponse(body: unknown, status = 200): Response {
  return {
    ok: true,
    status,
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

describe('market-compliance API client', () => {
  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('posts NC DR audit request with bearer token and returns typed response', async () => {
    const mockResponse = {
      scenario_id: 'pre_event_sandbagging_30pct',
      scenario_label: 'Pre-Event +30% Sandbagging Inflation (Sample)',
      scenario_description: 'Adversarial pre-event inflation',
      is_sample_preset: true,
      data_source: 'sample_preset',
      country: 'NL',
      environment_context: null,
      event_day_metered_kw: [120, 125, 130, 140],
      counterfactual_true_load_kw: [120, 125, 130, 180],
      benchmark: {
        all_settlements_conserved: true,
        best_method_id: 'weather_regression',
        methods: [],
      },
      gaming_audit: {
        risk_tier: 'high',
        composite_risk_score: 88.4,
        unearned_payout_eur: 31.2,
        mitigation_flags: ['REQUIRE_DMD_SUBMETER'],
      },
    } as unknown as NcDrAuditResponse

    const fetchSpy = vi
      .spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(makeOkResponse(mockResponse))

    const res = await runNcDrAudit('jwt-token-123', {
      preset: 'pre_event_sandbagging_30pct',
      environment_id: 11,
      sda_cap_fraction: 0.2,
    })

    expect(res.gaming_audit.risk_tier).toBe('high')
    expect(res.benchmark.all_settlements_conserved).toBe(true)
    expect(fetchSpy).toHaveBeenCalledTimes(1)

    const [url, init] = fetchSpy.mock.calls[0]
    expect(String(url)).toMatch(/\/api\/v1\/market-compliance\/nc-dr-audit$/)
    expect(init?.method).toBe('POST')
    expect((init?.headers as Record<string, string>)?.Authorization).toBe(
      'Bearer jwt-token-123',
    )
    expect(JSON.parse(String(init?.body))).toEqual({
      preset: 'pre_event_sandbagging_30pct',
      environment_id: 11,
      sda_cap_fraction: 0.2,
    })
  })

  it('posts 15-min MTU alignment request with bearer token and returns typed response', async () => {
    const mockResponse = {
      scenario_id: 'nl_solar_ramp_negative_prices',
      energy_conserved: true,
      energy_conservation_error_kwh: 0.0,
      peak_15min_kw: 210.5,
      peak_60min_kw: 175.2,
      brp_imbalance_reduction_pct: 62.4,
    } as unknown as Mtu15MinImpactResponse

    const fetchSpy = vi
      .spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(makeOkResponse(mockResponse))

    const res = await runMtu15MinImpact('jwt-token-456', {
      preset: 'nl_solar_ramp_negative_prices',
      capacity_tariff_eur_per_kw: 2.8,
    })

    expect(res.energy_conserved).toBe(true)
    expect(res.peak_15min_kw).toBeGreaterThan(res.peak_60min_kw)
    expect(fetchSpy).toHaveBeenCalledTimes(1)

    const [url, init] = fetchSpy.mock.calls[0]
    expect(String(url)).toMatch(/\/api\/v1\/market-compliance\/mtu-15min-impact$/)
    expect(init?.method).toBe('POST')
    expect((init?.headers as Record<string, string>)?.Authorization).toBe(
      'Bearer jwt-token-456',
    )
  })

  it('propagates ApiError on 404 foreign environment and 422 invalid MTU length', async () => {
    vi.spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(makeErrorResponse(404, { detail: 'Environment not found' }))
      .mockResolvedValueOnce(
        makeErrorResponse(422, {
          detail: [{ loc: ['body', 'load_15min_kw'], msg: 'length must be divisible by 4' }],
        }),
      )

    await expect(
      runNcDrAudit('jwt-token', { preset: 'clean_weather_shift_nl', environment_id: 9999 }),
    ).rejects.toThrow(ApiError)

    await expect(
      runMtu15MinImpact('jwt-token', {
        load_15min_kw: [10, 20, 30],
        pv_15min_kw: [0, 0, 0],
        price_15min_eur_per_mwh: [50, 50, 50],
      }),
    ).rejects.toThrow(/divisible by 4/)
  })
})
