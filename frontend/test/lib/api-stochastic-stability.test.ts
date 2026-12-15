import { afterEach, describe, expect, it, vi } from 'vitest'

import { ApiError } from '@/lib/api/core'
import {
  runFbmcZonal,
  runGridFormingBess,
  runStochasticCvar,
  type FbmcZonalRequest,
  type FbmcZonalResponse,
  type GridFormingBessRequest,
  type GridFormingBessResponse,
  type StochasticCvarRequest,
  type StochasticCvarResponse,
} from '@/lib/api/stochastic-stability'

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

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('stochastic-stability API client', () => {
  it('posts stochastic CVaR request with bearer token and AbortSignal', async () => {
    const sampleResponse = {
      status: 'optimal',
      stochastic_value: { evpi_eur: 12.5, vss_eur: 8.2 },
    } as unknown as StochasticCvarResponse
    const mockFetch = stubFetchWith(makeJsonResponse(sampleResponse))
    const controller = new AbortController()

    const payload: StochasticCvarRequest = {
      dt_hours: 1,
      da_import_price_eur_per_kwh: [0.1, 0.12, 0.2, 0.15],
      da_export_price_eur_per_kwh: [0.08, 0.1, 0.16, 0.12],
      scenarios: [
        {
          scenario_id: 's1',
          probability: 0.6,
          demand_kw: [40, 50, 60, 45],
          imb_deficit_price_eur_per_kwh: [0.15, 0.18, 0.28, 0.2],
          imb_surplus_price_eur_per_kwh: [0.05, 0.06, 0.1, 0.08],
        },
        {
          scenario_id: 's2',
          probability: 0.4,
          demand_kw: [60, 75, 90, 65],
          imb_deficit_price_eur_per_kwh: [0.2, 0.25, 0.4, 0.25],
          imb_surplus_price_eur_per_kwh: [0.04, 0.05, 0.08, 0.06],
        },
      ],
      risk_aversion: 0.5,
      cvar_alpha: 0.8,
      include_pareto_frontier: true,
    }

    const res = await runStochasticCvar('tok-123', payload, { signal: controller.signal })
    expect(res).toEqual(sampleResponse)

    const { url, init, headers } = getCall(mockFetch)
    expect(url).toContain('/stochastic-stability/stochastic-cvar')
    expect(init.method).toBe('POST')
    expect(init.signal).toBe(controller.signal)
    expect(headers.Authorization).toBe('Bearer tok-123')
    expect(headers['Content-Type']).toBe('application/json')
    expect(JSON.parse(String(init.body))).toEqual(payload)
  })

  it('posts grid-forming BESS request with exact MW/MWh tariff keys', async () => {
    const sampleResponse = {
      p_rated_mw: 10,
      e_capacity_mwh: 20,
      net_gfm_value_delta_eur: 420.5,
    } as unknown as GridFormingBessResponse
    const mockFetch = stubFetchWith(makeJsonResponse(sampleResponse))

    const payload: GridFormingBessRequest = {
      prices_eur_per_mwh: [35, 50, 120, 70],
      p_rated_mw: 10,
      e_capacity_mwh: 20,
      p_headroom_mw: 3,
      gfm_tariff_eur_per_mw_h: 14,
      gfm_tariff_eur_per_mvas_h: 1.8,
      include_timeseries: true,
      frequency_event: { delta_p_mw: -12 },
      weak_grid: { s_sc_mva: 14 },
    }

    const res = await runGridFormingBess('tok-gfm', payload)
    expect(res).toEqual(sampleResponse)

    const { url, init, headers } = getCall(mockFetch)
    expect(url).toContain('/stochastic-stability/grid-forming-bess')
    expect(init.method).toBe('POST')
    expect(headers.Authorization).toBe('Bearer tok-gfm')
    const sent = JSON.parse(String(init.body)) as Record<string, unknown>
    expect(sent.gfm_tariff_eur_per_mw_h).toBe(14)
    expect(sent.gfm_tariff_eur_per_mvas_h).toBe(1.8)
  })

  it('posts FBMC zonal coupling request omitting ram_mw when f_max_mw is set', async () => {
    const sampleResponse = {
      period_count: 1,
      baseline_deltas: { minram70_vs_fbmc_welfare_gain_eur: 1500 },
    } as unknown as FbmcZonalResponse
    const mockFetch = stubFetchWith(makeJsonResponse(sampleResponse))

    const payload: FbmcZonalRequest = {
      zones: ['DE', 'NL', 'BE'],
      cnecs: [
        {
          cnec_id: 'CNEC_1',
          ptdf: { DE: 0.6, NL: -0.3, BE: -0.3 },
          f_max_mw: 500,
          f_ref_mw: 260,
          frm_mw: 40,
          fav_mw: 0,
        },
      ],
      periods: [
        {
          period_id: 'H00',
          zonal_bids: {
            DE: {
              supply: [{ price_eur_mwh: 20, quantity_mw: 700 }],
              demand: [{ price_eur_mwh: 180, quantity_mw: 300 }],
            },
            NL: {
              supply: [{ price_eur_mwh: 90, quantity_mw: 300 }],
              demand: [{ price_eur_mwh: 200, quantity_mw: 400 }],
            },
            BE: {
              supply: [{ price_eur_mwh: 110, quantity_mw: 300 }],
              demand: [{ price_eur_mwh: 210, quantity_mw: 350 }],
            },
          },
        },
      ],
      minram_fraction: 0.7,
    }

    const res = await runFbmcZonal('tok-fbmc', payload)
    expect(res).toEqual(sampleResponse)

    const { url, init, headers } = getCall(mockFetch)
    expect(url).toContain('/stochastic-stability/fbmc-zonal')
    expect(init.method).toBe('POST')
    expect(headers.Authorization).toBe('Bearer tok-fbmc')
    const sent = JSON.parse(String(init.body)) as { cnecs: Record<string, unknown>[] }
    expect('ram_mw' in sent.cnecs[0]).toBe(false)
  })

  it('surfaces FastAPI 404 and 422 errors via ApiError', async () => {
    stubFetchWith(makeJsonResponse({ detail: 'Environment 999 not found' }, 404, 'Not Found'))
    await expect(
      runFbmcZonal('tok-404', {
        environment_id: 999,
        zones: ['DE', 'NL'],
        periods: [{ zonal_bids: {} }],
      }),
    ).rejects.toMatchObject({
      name: 'ApiError',
      status: 404,
      message: 'Environment 999 not found',
    })

    stubFetchWith(
      makeJsonResponse(
        {
          detail: [
            {
              loc: ['body', 'soc_init'],
              msg: 'soc_init must lie within GFM reserved SoC band',
            },
          ],
        },
        422,
        'Unprocessable Entity',
      ),
    )
    await expect(
      runGridFormingBess('tok-422', { prices_eur_per_mwh: [10, 20, 30, 40] }),
    ).rejects.toBeInstanceOf(ApiError)
  })
})
