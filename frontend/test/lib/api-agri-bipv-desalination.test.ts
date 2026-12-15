import { afterEach, describe, expect, it, vi } from 'vitest'

import {
  ApiError,
  buildAgrivoltaicsPreset,
  buildBipvSmartGlazingPreset,
  buildSwroDesalinationPreset,
  evaluateAgrivoltaics,
  evaluateBipvSmartGlazing,
  evaluateSwroDesalination,
} from '@/lib/api'

const mockFetch = vi.fn<typeof fetch>()

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

afterEach(() => {
  vi.unstubAllGlobals()
  mockFetch.mockReset()
})

describe('agri-bipv-desalination API client', () => {
  it('posts agrivoltaics payload with bearer token and AbortSignal', async () => {
    vi.stubGlobal('fetch', mockFetch)
    const sampleResponse = {
      horizon: { num_steps: 48 },
      reference: {},
      strategies: {},
      comparison: { total_value_gain_vs_pv_only_eur: 107.77 },
      hydrated_from_environment: null,
    }
    mockFetch.mockResolvedValueOnce(jsonResponse(sampleResponse))

    const controller = new AbortController()
    const payload = buildAgrivoltaicsPreset({ crop_type: 'lettuce' })
    const res = await evaluateAgrivoltaics('tok-agri', payload, controller.signal)

    expect(res).toEqual(sampleResponse)
    expect(mockFetch).toHaveBeenCalledTimes(1)
    const [url, init] = mockFetch.mock.calls[0]
    expect(String(url)).toContain('/agri-bipv-desalination/agrivoltaics')
    expect(init?.method).toBe('POST')
    expect(init?.signal).toBe(controller.signal)
    expect((init?.headers as Record<string, string>).Authorization).toBe('Bearer tok-agri')
    expect(JSON.parse(String(init?.body))).toMatchObject({
      crop_type: 'lettuce',
      dc_capacity_kw: 850,
    })
  })

  it('posts bipv smart-glazing payload and respects no-arbitrage pricing preset', async () => {
    vi.stubGlobal('fetch', mockFetch)
    const sampleResponse = {
      n_steps: 24,
      kpis: { net_electricity_bill_savings_eur: 49.1 },
      hydrated_from_environment: null,
    }
    mockFetch.mockResolvedValueOnce(jsonResponse(sampleResponse))

    const payload = buildBipvSmartGlazingPreset()
    expect(payload.solar_zenith_deg.every((z) => z >= 0 && z <= 180)).toBe(true)
    const imp = payload.import_price_eur_per_kwh as number[]
    const exp = payload.export_price_eur_per_kwh as number[]
    expect(exp.every((v, i) => v <= imp[i])).toBe(true)

    const res = await evaluateBipvSmartGlazing('tok-bipv', payload)
    expect(res).toEqual(sampleResponse)
    const [url, init] = mockFetch.mock.calls[0]
    expect(String(url)).toContain('/agri-bipv-desalination/bipv-smart-glazing')
    expect((init?.headers as Record<string, string>).Authorization).toBe('Bearer tok-bipv')
  })

  it('posts swro desalination payload with valid open-interval recovery ratio and surfaces 422 ApiError', async () => {
    vi.stubGlobal('fetch', mockFetch)
    const payload = buildSwroDesalinationPreset()
    const rec = payload.membrane_physics?.recovery_ratio ?? 0
    expect(rec).toBeGreaterThan(0.2)
    expect(rec).toBeLessThan(0.65)
    expect('retention_per_hour' in payload).toBe(false)
    expect('evaporation_loss_per_hour' in payload).toBe(false)

    mockFetch.mockResolvedValueOnce(
      jsonResponse({ detail: 'recovery_ratio must be in (0.20, 0.65)' }, 422),
    )

    await expect(evaluateSwroDesalination('tok-swro', payload)).rejects.toThrow(ApiError)
    const [url] = mockFetch.mock.calls[0]
    expect(String(url)).toContain('/agri-bipv-desalination/swro-desalination')
  })
})
