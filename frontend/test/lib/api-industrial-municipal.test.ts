import { afterEach, describe, expect, it, vi } from 'vitest'

import { ApiError } from '@/lib/api/core'
import {
  runFuelSwitchingEts,
  runSteamAirFlex,
  runUrbanPublicFlex,
  runWaterPumping,
} from '@/lib/api/industrial-municipal'

function makeOkResponse(body: unknown, status = 200): Response {
  return {
    ok: true,
    status,
    statusText: 'OK',
    json: () => Promise.resolve(body),
  } as unknown as Response
}

function makeErrorResponse(body: unknown, status = 422): Response {
  return {
    ok: false,
    status,
    statusText: 'Unprocessable Entity',
    json: () => Promise.resolve(body),
  } as unknown as Response
}

describe('industrial-municipal API client', () => {
  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('POSTs fuel-switching-ets payload with Bearer auth header', async () => {
    const mockRes = { metadata: { n_steps: 4 }, comparison: { dominance_satisfied: true } }
    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(makeOkResponse(mockRes))

    const result = await runFuelSwitchingEts('tok-123', {
      heat_demand_kw_th: [100, 100, 100, 100],
      electricity_price_eur_per_kwh: [0.05, 0.05, 0.15, 0.15],
      gas_price_eur_per_kwh: 0.06,
      gas_boiler: { max_th_kw: 500 },
    })

    expect(result).toEqual(mockRes)
    expect(fetchSpy).toHaveBeenCalledTimes(1)
    const [url, init] = fetchSpy.mock.calls[0]
    expect(String(url)).toContain('/industrial-municipal/fuel-switching-ets')
    expect(init?.method).toBe('POST')
    expect((init?.headers as Record<string, string>).Authorization).toBe('Bearer tok-123')
  })

  it('POSTs steam-air-flex payload preserving EUR/MWh keys', async () => {
    const mockRes = { status: 'optimal', mode: 'coupled', plant_summary: { cost_savings_eur: 120 } }
    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(makeOkResponse(mockRes))

    const result = await runSteamAirFlex('tok-456', {
      electricity_prices_eur_per_mwh: [40, 50, 180, 120],
      steam_header: {
        steam_demand_kw_th: [500, 500, 500, 500],
        gas_price_eur_per_mwh: 50,
        p_eb_max_kw_th: 600,
        p_gb_max_kw_th: 600,
      },
    })

    expect(result).toEqual(mockRes)
    const [url, init] = fetchSpy.mock.calls[0]
    expect(String(url)).toContain('/industrial-municipal/steam-air-flex')
    expect(JSON.parse(String(init?.body)).steam_header.gas_price_eur_per_mwh).toBe(50)
  })

  it('POSTs water-pumping payload preserving step_hours key', async () => {
    const mockRes = { step_hours: 1, kpis: { fire_reserve_respected: true } }
    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(makeOkResponse(mockRes))

    const result = await runWaterPumping('tok-789', {
      step_hours: 1.0,
      water_demand_m3_per_h: [100, 120, 140, 110],
      electricity_price_eur_per_kwh: [0.04, 0.05, 0.18, 0.08],
      pump: { h_static_m: 35, q_max_m3_per_h: 250 },
      reservoir: { capacity_m3: 2000, v_fire_reserve_m3: 500 },
    })

    expect(result).toEqual(mockRes)
    const [url, init] = fetchSpy.mock.calls[0]
    expect(String(url)).toContain('/industrial-municipal/water-pumping')
    expect(JSON.parse(String(init?.body)).step_hours).toBe(1.0)
  })

  it('POSTs urban-public-flex payload with exact import_price_eur_kwh key and surfaces ApiError', async () => {
    const mockRes = { kpis: { en13201_safety_compliance_rate: 1.0 } }
    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(makeOkResponse(mockRes))

    const result = await runUrbanPublicFlex('tok-abc', {
      import_price_eur_kwh: [0.05, 0.06, 0.18, 0.12],
      swap_cabinet: { num_bays: 24, swap_demand_packs: [1, 2, 3, 2] },
    })
    expect(result).toEqual(mockRes)
    const [url, init] = fetchSpy.mock.calls[0]
    expect(String(url)).toContain('/industrial-municipal/urban-public-flex')
    expect(JSON.parse(String(init?.body)).import_price_eur_kwh).toEqual([0.05, 0.06, 0.18, 0.12])

    fetchSpy.mockResolvedValueOnce(makeErrorResponse({ detail: 'Environment not found' }, 404))
    await expect(
      runUrbanPublicFlex('tok-abc', {
        environment_id: 999,
        import_price_eur_kwh: [0.05, 0.06, 0.18, 0.12],
        swap_cabinet: { num_bays: 24 },
      }),
    ).rejects.toThrow(ApiError)
  })
})
