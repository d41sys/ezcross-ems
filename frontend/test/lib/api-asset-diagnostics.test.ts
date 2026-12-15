import { afterEach, describe, expect, it, vi } from 'vitest'

import {
  analyzeBessThermal,
  analyzePvIec61724,
  analyzeSecondLifeRacks,
  validateEnvironmentSite,
} from '@/lib/api'

function makeOkResponse(body: unknown, status = 200): Response {
  return {
    ok: true,
    status,
    statusText: 'OK',
    json: () => Promise.resolve(body),
  } as unknown as Response
}

describe('asset diagnostics API helpers', () => {
  afterEach(() => vi.restoreAllMocks())

  it('POSTs second-life BESS racks analysis with bearer token and payload', async () => {
    const mockFetch = vi.fn().mockResolvedValue(
      makeOkResponse({
        preset_used: 'bengtsfors_3500kwh',
        is_sample_data: true,
        summary: { num_racks: 10 },
      }),
    )
    vi.stubGlobal('fetch', mockFetch)

    const result = await analyzeSecondLifeRacks('jwt-token', {
      preset: 'bengtsfors_3500kwh',
      modules_per_string: 4,
      min_soh_threshold: 0.6,
    })

    const [url, options] = mockFetch.mock.calls[0] as [string, RequestInit]
    expect(url).toContain('/asset-diagnostics/second-life-racks')
    expect(options.method).toBe('POST')
    expect((options.headers as Record<string, string>)['Authorization']).toBe(
      'Bearer jwt-token',
    )
    expect(JSON.parse(options.body as string)).toEqual({
      preset: 'bengtsfors_3500kwh',
      modules_per_string: 4,
      min_soh_threshold: 0.6,
    })
    expect(result.summary.num_racks).toBe(10)
  })

  it('POSTs electro-thermal BESS setpoint optimization request', async () => {
    const mockFetch = vi.fn().mockResolvedValue(
      makeOkResponse({
        preset_used: 'summer_peak_lfp',
        is_sample_data: true,
        comparison: { net_savings_eur: 14.2 },
      }),
    )
    vi.stubGlobal('fetch', mockFetch)

    const result = await analyzeBessThermal('jwt-token', {
      preset: 'summer_peak_lfp',
      chemistry: 'lfp',
      include_setpoint_tradeoff: true,
    })

    const [url, options] = mockFetch.mock.calls[0] as [string, RequestInit]
    expect(url).toContain('/asset-diagnostics/bess-thermal')
    expect(options.method).toBe('POST')
    expect(JSON.parse(options.body as string)).toEqual({
      preset: 'summer_peak_lfp',
      chemistry: 'lfp',
      include_setpoint_tradeoff: true,
    })
    expect(result.comparison.net_savings_eur).toBe(14.2)
  })

  it('POSTs PV IEC 61724 performance and fault diagnostics request', async () => {
    const mockFetch = vi.fn().mockResolvedValue(
      makeOkResponse({
        preset_used: 'inverter_clipping',
        is_sample_data: true,
        reconciliation: { all_checks_passed: true },
      }),
    )
    vi.stubGlobal('fetch', mockFetch)

    const result = await analyzePvIec61724('jwt-token', {
      preset: 'inverter_clipping',
      environment_id: 7,
    })

    const [url, options] = mockFetch.mock.calls[0] as [string, RequestInit]
    expect(url).toContain('/asset-diagnostics/pv-iec61724')
    expect(options.method).toBe('POST')
    expect(JSON.parse(options.body as string)).toEqual({
      preset: 'inverter_clipping',
      environment_id: 7,
    })
    expect(result.reconciliation.all_checks_passed).toBe(true)
  })

  it('GETs site commissioning validation for an owned environment ID', async () => {
    const mockFetch = vi.fn().mockResolvedValue(
      makeOkResponse({
        environment_id: 12,
        environment_name: 'Campus Grid',
        country: 'NL',
        valid: true,
        error_count: 0,
        warning_count: 0,
        asset_count: 3,
        building_count: 1,
        grid_export_limit_kw: 400,
        issues: [],
      }),
    )
    vi.stubGlobal('fetch', mockFetch)

    const result = await validateEnvironmentSite('jwt-token', 12)

    const [url, options] = mockFetch.mock.calls[0] as [string, RequestInit]
    expect(url).toContain('/asset-diagnostics/site-validation/12')
    expect(options.cache).toBe('no-store')
    expect((options.headers as Record<string, string>)['Authorization']).toBe(
      'Bearer jwt-token',
    )
    expect(result.valid).toBe(true)
  })
})
