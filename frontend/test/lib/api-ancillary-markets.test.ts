import { afterEach, describe, expect, it, vi } from 'vitest'

import {
  ApiError,
  runAncillaryRevenueStack,
  runPortfolioPrequalification,
  type PortfolioPrequalificationResponse,
  type RevenueStackResponse,
} from '@/lib/api'

function makeOkResponse(body: unknown, status = 200): Response {
  return {
    ok: true,
    status,
    statusText: 'OK',
    json: () => Promise.resolve(body),
  } as unknown as Response
}

describe('ancillary-markets API client', () => {
  afterEach(() => vi.restoreAllMocks())

  it('POSTs revenue stack request with Authorization header and returns typed response', async () => {
    const sampleResponse: Partial<RevenueStackResponse> = {
      data_source: 'sample_preset',
      preset_id: 'se_bengtsfors_3500kwh_fcr_afrr',
      country: 'SE',
      n_steps: 24,
      dt_hours: 1.0,
      feasible: true,
      energy_reconciled: true,
      revenue_reconciled: true,
      net_value_eur: 1120.5,
      da_only_net_value_eur: 245.2,
      stacking_uplift_eur: 875.3,
    }
    const mockFetch = vi.fn().mockResolvedValue(makeOkResponse(sampleResponse))
    vi.stubGlobal('fetch', mockFetch)

    const result = await runAncillaryRevenueStack('jwt-token-123', {
      sample_preset: 'se_bengtsfors_3500kwh_fcr_afrr',
      horizon_steps: 24,
      fcr_ler_duration_h: 0.5,
    })

    const [url, options] = mockFetch.mock.calls[0] as [string, RequestInit]
    expect(url).toContain('/ancillary-markets/revenue-stack')
    expect(options.method).toBe('POST')
    const headers = options.headers as Record<string, string>
    expect(headers['Authorization']).toBe('Bearer jwt-token-123')
    expect(JSON.parse(options.body as string)).toEqual({
      sample_preset: 'se_bengtsfors_3500kwh_fcr_afrr',
      horizon_steps: 24,
      fcr_ler_duration_h: 0.5,
    })
    expect(result.revenue_reconciled).toBe(true)
    expect(result.stacking_uplift_eur).toBe(875.3)
  })

  it('POSTs portfolio prequalification request and propagates ApiError on 404/422', async () => {
    const samplePortfolio: Partial<PortfolioPrequalificationResponse> = {
      data_source: 'sample_preset',
      preset_id: 'se_bengtsfors_mixed_vpp',
      country: 'SE',
      included_assets: [],
      excluded_assets: [],
    }
    const mockFetch = vi.fn().mockResolvedValue(makeOkResponse(samplePortfolio))
    vi.stubGlobal('fetch', mockFetch)

    const result = await runPortfolioPrequalification('jwt-token-456', {
      sample_preset: 'se_bengtsfors_mixed_vpp',
      confidence_level: 0.95,
      run_sample_activation: true,
    })

    const [url, options] = mockFetch.mock.calls[0] as [string, RequestInit]
    expect(url).toContain('/ancillary-markets/portfolio-prequalification')
    expect(options.method).toBe('POST')
    const headers = options.headers as Record<string, string>
    expect(headers['Authorization']).toBe('Bearer jwt-token-456')
    expect(result.preset_id).toBe('se_bengtsfors_mixed_vpp')

    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue({
        ok: false,
        status: 404,
        statusText: 'Not Found',
        json: () => Promise.resolve({ detail: 'Environment not found' }),
      } as unknown as Response),
    )

    await expect(
      runPortfolioPrequalification('jwt-token-456', { environment_id: 99999 }),
    ).rejects.toThrow(ApiError)
  })
})
