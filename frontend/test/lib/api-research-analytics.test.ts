/**
 * Unit tests for the Research Analytics Studio frontend API client (all 7 helpers).
 */
import { afterEach, describe, expect, it, vi } from 'vitest'

import { ApiError } from '@/lib/api/core'
import {
  getAnalyticsCatalog,
  runBatteryDegradation,
  runCapacitySweep,
  runCarbonAccounting,
  runConformalPriceForecast,
  runIpmvpMv,
  runOpenAdrDrEvent,
} from '@/lib/api/research-analytics'

type CapturedCall = {
  url: string
  init: RequestInit
  headers: Record<string, string>
}

function makeOkResponse(body: unknown, status = 200): Response {
  return {
    ok: true,
    status,
    statusText: 'OK',
    json: () => Promise.resolve(body),
  } as unknown as Response
}

function makeErrorResponse(status: number, body: unknown, statusText = 'Error'): Response {
  return {
    ok: false,
    status,
    statusText,
    json: () => Promise.resolve(body),
  } as unknown as Response
}

function stubFetch(response: Response) {
  const mockFetch = vi.fn().mockResolvedValue(response)
  vi.stubGlobal('fetch', mockFetch)
  return {
    mockFetch,
    getCall(index = 0): CapturedCall {
      const [url, init] = mockFetch.mock.calls[index] as [string, RequestInit]
      return {
        url,
        init,
        headers: (init.headers ?? {}) as Record<string, string>,
      }
    },
  }
}

afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

describe('research-analytics API client', () => {
  it('calls GET /analytics/catalog with bearer token and no-store cache', async () => {
    const payload = { modules: [{ code: 'P11', slug: 'carbon', status: 'ready' }] }
    const { getCall } = stubFetch(makeOkResponse(payload))

    const res = await getAnalyticsCatalog({ token: 'tok-123' })

    expect(res).toEqual(payload)
    const call = getCall()
    expect(call.url).toContain('/analytics/catalog')
    expect(call.init.method).toBeUndefined()
    expect(call.init.cache).toBe('no-store')
    expect(call.headers.Authorization).toBe('Bearer tok-123')
  })

  it('calls POST /analytics/carbon (P11) with JSON payload', async () => {
    const response = { country: 'NL', intervals: 4 }
    const { getCall } = stubFetch(makeOkResponse(response))

    const res = await runCarbonAccounting(
      { simulation_id: 42, country: 'NL' },
      { token: 'tok-p11' },
    )

    expect(res).toEqual(response)
    const call = getCall()
    expect(call.url).toContain('/analytics/carbon')
    expect(call.init.method).toBe('POST')
    expect(JSON.parse(String(call.init.body))).toEqual({ simulation_id: 42, country: 'NL' })
    expect(call.headers.Authorization).toBe('Bearer tok-p11')
  })

  it('calls POST /analytics/battery-degradation (P13) with chemistry and SoC series', async () => {
    const response = { summary: { chemistry: 'LFP', lcos_eur_per_mwh: 95.4 } }
    const { getCall } = stubFetch(makeOkResponse(response))

    const res = await runBatteryDegradation(
      { soc_series: [0.2, 0.8, 0.2], chemistry: 'LFP', capacity_kwh: 100 },
      { token: 'tok-p13' },
    )

    expect(res).toEqual(response)
    const call = getCall()
    expect(call.url).toContain('/analytics/battery-degradation')
    expect(call.init.method).toBe('POST')
    expect(JSON.parse(String(call.init.body))).toMatchObject({
      chemistry: 'LFP',
      capacity_kwh: 100,
    })
  })

  it('calls POST /analytics/capacity-sweep (P15) with load and PV grid bounds', async () => {
    const response = { optimal: { pv_kwp: 60, bess_kwh: 80 } }
    const { getCall } = stubFetch(makeOkResponse(response))

    const res = await runCapacitySweep(
      {
        load_kw: [20, 40],
        pv_unit_profile_kw_per_kwp: [0.2, 0.8],
        pv_min_kwp: 0,
        pv_max_kwp: 100,
        pv_steps: 5,
      },
      { token: 'tok-p15' },
    )

    expect(res).toEqual(response)
    const call = getCall()
    expect(call.url).toContain('/analytics/capacity-sweep')
    expect(call.init.method).toBe('POST')
    expect(JSON.parse(String(call.init.body))).toMatchObject({ pv_max_kwp: 100, pv_steps: 5 })
  })

  it('calls POST /analytics/conformal-price-forecast (P16)', async () => {
    const response = { method: 'split', diagnostics: { picp: 0.92 } }
    const { getCall } = stubFetch(makeOkResponse(response))

    const res = await runConformalPriceForecast(
      { method: 'split', alpha: 0.1, y_cal: [50, 60], y_hat_cal: [52, 58] },
      { token: 'tok-p16' },
    )

    expect(res).toEqual(response)
    const call = getCall()
    expect(call.url).toContain('/analytics/conformal-price-forecast')
    expect(call.init.method).toBe('POST')
    expect(JSON.parse(String(call.init.body))).toMatchObject({ method: 'split', alpha: 0.1 })
  })

  it('calls POST /analytics/ipmvp-mv (P17)', async () => {
    const response = { audit_summary: { ashrae14_compliant: true, total_avoided_kwh: 1850 } }
    const { getCall } = stubFetch(makeOkResponse(response))

    const res = await runIpmvpMv(
      {
        baseline_temp_c: [5, 10, 15],
        baseline_energy_kwh: [1500, 1300, 1100],
        reporting_temp_c: [8, 12],
        reporting_energy_kwh: [1100, 950],
        model_type: '3P_H',
      },
      { token: 'tok-p17' },
    )

    expect(res).toEqual(response)
    const call = getCall()
    expect(call.url).toContain('/analytics/ipmvp-mv')
    expect(call.init.method).toBe('POST')
    expect(JSON.parse(String(call.init.body))).toMatchObject({ model_type: '3P_H' })
  })

  it('calls POST /analytics/dr-event (P19) and propagates ApiError on 422', async () => {
    const response = { reconciliation_ok: true, mv_settlement: { net_payout_eur: 42.5 } }
    const { getCall } = stubFetch(makeOkResponse(response))

    const res = await runOpenAdrDrEvent(
      {
        site_net_import_kw: [100, 70],
        metered_load_kw: [100, 70],
        events: [],
        historical_days: [{ day_id: 'd1', load_kw: [100, 100] }],
        event_start_step: 1,
        event_end_step: 2,
        committed_reduction_kw: 25,
        energy_payment_eur_per_kwh: 0.85,
        x_days: 1,
        y_days: 1,
      },
      { token: 'tok-p19' },
    )

    expect(res).toEqual(response)
    const call = getCall()
    expect(call.url).toContain('/analytics/dr-event')
    expect(call.init.method).toBe('POST')

    stubFetch(makeErrorResponse(422, { detail: 'x_days must be <= y_days' }))
    await expect(
      runOpenAdrDrEvent(
        {
          site_net_import_kw: [100],
          metered_load_kw: [100],
          events: [],
          historical_days: [{ day_id: 'd1', load_kw: [100] }],
          event_start_step: 0,
          event_end_step: 1,
          committed_reduction_kw: 25,
          energy_payment_eur_per_kwh: 0.85,
          x_days: 5,
          y_days: 2,
        },
        { token: 'tok-p19' },
      ),
    ).rejects.toThrow(ApiError)
  })
})
