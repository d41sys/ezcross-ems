import { afterEach, describe, expect, it, vi } from 'vitest'

import { ApiError } from '@/lib/api/core'
import {
  computeFlexibilityRegion,
  generateMarketOffers,
  getFlexibilityProducts,
  type FlexibilityRegionResponse,
  type MarketOffersResponse,
  type MarketProductsResponse,
} from '@/lib/api/flexibility'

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

describe('frontend/lib/api/flexibility.ts', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
    vi.restoreAllMocks()
  })

  it('computeFlexibilityRegion POSTs to /api/v1/flexibility/region with bearer token and payload', async () => {
    const sampleRegion: FlexibilityRegionResponse = {
      environment_id: 12,
      environment_name: 'TU/e Microgrid',
      country: 'NL',
      horizon_steps: 24,
      dt_hours: 1.0,
      confidence_level: 0.9,
      asset_count: 2,
      building_count: 1,
      p_up_kw: [350],
      p_down_kw: [320],
      e_up_kwh: [350],
      e_down_kwh: [320],
      peak_up_kw: 350,
      peak_down_kw: 320,
      total_up_energy_kwh: 350,
      total_down_energy_kwh: 320,
      per_asset_contributions: [],
      raw_region: {},
    }
    const mockFetch = stubFetchWith(makeJsonResponse(sampleRegion))

    const res = await computeFlexibilityRegion('tok-flex', {
      environment_id: 12,
      horizon_steps: 24,
      dt_hours: 1.0,
      confidence_level: 0.9,
      grid_limit_kw: 500,
    })

    expect(res).toEqual(sampleRegion)
    const { url, init, headers } = getCall(mockFetch)
    expect(url).toBe('/api/v1/flexibility/region')
    expect(init.method).toBe('POST')
    expect(headers.Authorization).toBe('Bearer tok-flex')
    expect(JSON.parse(init.body as string)).toEqual({
      environment_id: 12,
      horizon_steps: 24,
      dt_hours: 1.0,
      confidence_level: 0.9,
      grid_limit_kw: 500,
    })
  })

  it('generateMarketOffers POSTs to /api/v1/flexibility/market-offers with product filters', async () => {
    const sampleOffers: MarketOffersResponse = {
      environment_id: 12,
      environment_name: 'TU/e Microgrid',
      country: 'NL',
      flexibility_region: {
        environment_id: 12,
        environment_name: 'TU/e Microgrid',
        country: 'NL',
        horizon_steps: 96,
        dt_hours: 0.25,
        confidence_level: 0.95,
        asset_count: 3,
        building_count: 2,
        peak_up_kw: 420,
        peak_down_kw: 390,
        total_up_energy_kwh: 750,
        total_down_energy_kwh: 700,
        p_up_kw: [420],
        p_down_kw: [390],
        nominal_p_up_kw: [450],
        nominal_p_down_kw: [420],
        e_up_kwh: [750],
        e_down_kwh: [700],
        per_asset_contributions: [],
      },
      offers: [
        {
          product_code: 'FCR',
          service_key: 'FCR',
          market_name: 'FCR (TenneT)',
          operator: 'TenneT',
          eligible: true,
          eligible_directions: ['symmetric'],
          ineligibility_reasons: [],
          min_bid_mw: 0.1,
          symmetric_required: true,
          max_activation_time_s: 30,
          min_sustained_minutes: 15,
          offered_up_kw: 390,
          offered_down_kw: 390,
          offered_energy_kwh: 700,
          estimated_revenue_eur: 135.72,
          activation_window_steps: [0, 1, 2, 3],
          dispatch_schedule_kw: [390],
        },
      ],
      eligible_product_count: 1,
      total_estimated_revenue_eur: 135.72,
      recommended_stack: [],
    }
    const mockFetch = stubFetchWith(makeJsonResponse(sampleOffers))

    const res = await generateMarketOffers('tok-offers', {
      environment_id: 12,
      country: 'NL',
      horizon_steps: 96,
      dt_hours: 0.25,
      confidence_level: 0.95,
      products: ['DA', 'FCR', 'GOPACS'],
    })

    expect(res).toEqual(sampleOffers)
    const { url, init, headers } = getCall(mockFetch)
    expect(url).toBe('/api/v1/flexibility/market-offers')
    expect(init.method).toBe('POST')
    expect(headers.Authorization).toBe('Bearer tok-offers')
    expect(JSON.parse(init.body as string)).toEqual({
      environment_id: 12,
      country: 'NL',
      horizon_steps: 96,
      dt_hours: 0.25,
      confidence_level: 0.95,
      products: ['DA', 'FCR', 'GOPACS'],
    })
  })

  it('getFlexibilityProducts GETs /api/v1/flexibility/products with and without country filter', async () => {
    const catalog: MarketProductsResponse = {
      country: 'SE',
      products: [],
      by_country: { SE: [] },
    }
    const allMock = stubFetchWith(makeJsonResponse(catalog))
    await getFlexibilityProducts('tok-prod')
    expect(getCall(allMock).url).toBe('/api/v1/flexibility/products')
    expect(getCall(allMock).headers.Authorization).toBe('Bearer tok-prod')

    const seMock = stubFetchWith(makeJsonResponse(catalog))
    const res = await getFlexibilityProducts('tok-prod', 'SE')
    expect(res).toEqual(catalog)
    expect(getCall(seMock).url).toBe('/api/v1/flexibility/products?country=SE')
  })

  it('propagates ApiError on HTTP failure responses', async () => {
    stubFetchWith(makeJsonResponse({ detail: 'Environment not found' }, 404, 'Not Found'))

    await expect(
      computeFlexibilityRegion('tok-err', { environment_id: 9999 }),
    ).rejects.toSatisfy((err: unknown) => {
      expect(err).toBeInstanceOf(ApiError)
      const apiErr = err as ApiError
      expect(apiErr.status).toBe(404)
      expect(apiErr.message).toBe('Environment not found')
      return true
    })
  })
})
