import { afterEach, describe, expect, it, vi } from 'vitest'

import {
  type ApiError,
  getBiddingZones,
  getDayAheadPrices,
  saveDayAheadAsTariffDataset,
} from '@/lib/api'

function makeResponse(body: unknown, status = 200): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    statusText: status === 200 || status === 201 ? 'OK' : 'Error',
    json: () => Promise.resolve(body),
  } as unknown as Response
}

describe('market-prices API client', () => {
  afterEach(() => vi.restoreAllMocks())

  it('GETs supported European bidding zones with bearer token', async () => {
    const zones = [
      {
        code: 'NL',
        name: 'Netherlands',
        country: 'NL',
        eic: '10YNL----------L',
        currency: 'EUR',
        default_resolution_minutes: 15,
      },
    ]
    const mockFetch = vi.fn().mockResolvedValue(makeResponse(zones))
    vi.stubGlobal('fetch', mockFetch)

    const result = await getBiddingZones('secret-token')

    expect(result).toEqual(zones)
    const [url, options] = mockFetch.mock.calls[0] as [string, RequestInit]
    expect(url).toContain('/market-prices/zones')
    expect((options.headers as Record<string, string>)['Authorization']).toBe(
      'Bearer secret-token',
    )
  })

  it('GETs day-ahead prices with default 15-minute resolution query params', async () => {
    const payload = {
      zone: 'NL',
      country: 'NL',
      currency: 'EUR',
      start_date: '2026-05-01',
      end_date: '2026-05-02',
      resolution_minutes: 15,
      native_resolution_minutes: 15,
      source: 'Energy-Charts (Fraunhofer ISE / ENTSO-E)',
      cached: false,
      summary: {
        mean_eur_mwh: 65.5,
        min_eur_mwh: -10.0,
        max_eur_mwh: 145.0,
        peak_spread_eur_mwh: 155.0,
        negative_price_steps: 2,
        step_count: 192,
      },
      points: [
        { timestamp: '2026-05-01T00:00:00Z', price_eur_mwh: 80.0, price_eur_kwh: 0.08 },
      ],
    }
    const mockFetch = vi.fn().mockResolvedValue(makeResponse(payload))
    vi.stubGlobal('fetch', mockFetch)

    const result = await getDayAheadPrices(
      { zone: 'NL', startDate: '2026-05-01', endDate: '2026-05-02' },
      'tok-123',
    )

    expect(result).toEqual(payload)
    const [url] = mockFetch.mock.calls[0] as [string]
    expect(url).toContain(
      '/market-prices/day-ahead?zone=NL&start_date=2026-05-01&end_date=2026-05-02&resolution_minutes=15',
    )
  })

  it('GETs day-ahead prices with explicit 60-minute resolution', async () => {
    const mockFetch = vi.fn().mockResolvedValue(makeResponse({ points: [] }))
    vi.stubGlobal('fetch', mockFetch)

    await getDayAheadPrices(
      {
        zone: 'DE-LU',
        startDate: '2026-05-01',
        endDate: '2026-05-01',
        resolutionMinutes: 60,
      },
      'tok-123',
    )

    const [url] = mockFetch.mock.calls[0] as [string]
    expect(url).toContain('zone=DE-LU')
    expect(url).toContain('resolution_minutes=60')
  })

  it('POSTs save-dataset payload and returns created tariff dataset metadata', async () => {
    const saved = {
      dataset: {
        id: 42,
        name: 'NL Day-Ahead May 1',
        description: 'Day-ahead spot prices',
        file_type: 'CSV',
        category: 'TARIFF',
        file_size_bytes: 512,
        row_count: 24,
        metadata_: { zone: 'NL', resolution_minutes: 60 },
        tags: ['day-ahead', 'nl'],
        uploaded_by: 1,
        created_at: '2026-05-02T00:00:00Z',
        updated_at: '2026-05-02T00:00:00Z',
      },
      zone: 'NL',
      resolution_minutes: 60,
      native_resolution_minutes: 15,
      step_count: 24,
      source: 'Energy-Charts (Fraunhofer ISE / ENTSO-E)',
      cached: true,
    }
    const mockFetch = vi.fn().mockResolvedValue(makeResponse(saved, 201))
    vi.stubGlobal('fetch', mockFetch)

    const res = await saveDayAheadAsTariffDataset(
      {
        zone: 'NL',
        start_date: '2026-05-01',
        end_date: '2026-05-01',
        resolution_minutes: 60,
        name: 'NL Day-Ahead May 1',
      },
      'tok-save',
    )

    expect(res.dataset.id).toBe(42)
    expect(res.dataset.category).toBe('TARIFF')
    const [url, options] = mockFetch.mock.calls[0] as [string, RequestInit]
    expect(url).toContain('/market-prices/day-ahead/save-dataset')
    expect(options.method).toBe('POST')
    expect(JSON.parse(options.body as string)).toEqual({
      zone: 'NL',
      start_date: '2026-05-01',
      end_date: '2026-05-01',
      resolution_minutes: 60,
      name: 'NL Day-Ahead May 1',
    })
  })

  it('propagates ApiError on upstream 502 failure', async () => {
    const mockFetch = vi.fn().mockResolvedValue(
      makeResponse({ detail: 'Day-ahead price request failed' }, 502),
    )
    vi.stubGlobal('fetch', mockFetch)

    await expect(
      getDayAheadPrices(
        { zone: 'SE3', startDate: '2026-05-01', endDate: '2026-05-01' },
        'tok-err',
      ),
    ).rejects.toMatchObject({
      name: 'ApiError',
      status: 502,
      message: 'Day-ahead price request failed',
    } satisfies Partial<ApiError>)
  })
})
