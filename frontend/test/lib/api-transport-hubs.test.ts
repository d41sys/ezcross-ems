import { afterEach, describe, expect, it, vi } from 'vitest'

import { ApiError } from '@/lib/api/core'
import {
  runAirportEgse,
  runPortColdIroning,
  runRailRegenEss,
} from '@/lib/api/transport-hubs'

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

describe('transport-hubs API client', () => {
  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('POSTs port-cold-ironing payload with Bearer auth and required berth max_power_kw', async () => {
    const mockRes = {
      horizon_steps: 4,
      step_hours: 1.0,
      energy_summary: { ops_coverage_ratio: 0.9 },
      financials: { total_cost_savings_eur: 1200 },
    }
    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(makeOkResponse(mockRes))
    const controller = new AbortController()

    const result = await runPortColdIroning(
      'tok-port',
      {
        horizon_steps: 4,
        step_hours: 1.0,
        substation_limit_kw: 3000,
        berths: [
          { berth_id: 'B1', ops_type: 'hvsc_6_6kv', max_power_kw: 2000 },
          { berth_id: 'B2', ops_type: 'none', max_power_kw: 0 },
        ],
      },
      controller.signal,
    )

    expect(result).toEqual(mockRes)
    expect(fetchSpy).toHaveBeenCalledTimes(1)
    const [url, init] = fetchSpy.mock.calls[0]
    expect(String(url)).toContain('/transport-hubs/port-cold-ironing')
    expect(init?.method).toBe('POST')
    expect(init?.signal).toBe(controller.signal)
    expect((init?.headers as Record<string, string>).Authorization).toBe('Bearer tok-port')
    const parsedBody = JSON.parse(String(init?.body))
    expect(parsedBody.step_hours).toBe(1.0)
    expect(parsedBody.berths[1].max_power_kw).toBe(0)
  })

  it('POSTs airport-egse payload preserving plural import_prices_eur_per_kwh and dt_hours', async () => {
    const mockRes = {
      kpis: { total_opex_savings_eur: 450, peak_feeder_reduction_kw: 180 },
    }
    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(makeOkResponse(mockRes))

    const result = await runAirportEgse('tok-air', {
      import_prices_eur_per_kwh: [0.05, 0.06, 0.22, 0.14],
      dt_hours: 1.0,
      peak_demand_charge_eur_per_kw: 12,
    })

    expect(result).toEqual(mockRes)
    const [url, init] = fetchSpy.mock.calls[0]
    expect(String(url)).toContain('/transport-hubs/airport-egse')
    const parsedBody = JSON.parse(String(init?.body))
    expect(parsedBody.import_prices_eur_per_kwh).toEqual([0.05, 0.06, 0.22, 0.14])
    expect(parsedBody.dt_hours).toBe(1.0)
  })

  it('POSTs rail-regen-ess payload with positive ESS sizing and surfaces ApiError on 404', async () => {
    const mockRes = {
      horizon_steps: 4,
      kpis: { rheostatic_waste_avoided_kwh: 320, total_cost_savings_eur: 210 },
    }
    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(makeOkResponse(mockRes))

    const result = await runRailRegenEss('tok-rail', {
      traction_demand_kw: [500, 1200, 1400, 700],
      regen_braking_kw: [150, 400, 450, 200],
      import_price_eur_per_kwh: [0.05, 0.15, 0.22, 0.08],
      step_hours: 1.0,
      capacity_kwh: 1500,
      p_charge_max_kw: 1000,
      p_discharge_max_kw: 1000,
    })

    expect(result).toEqual(mockRes)
    const [url, init] = fetchSpy.mock.calls[0]
    expect(String(url)).toContain('/transport-hubs/rail-regen-ess')
    const parsedBody = JSON.parse(String(init?.body))
    expect(parsedBody.capacity_kwh).toBe(1500)
    expect(parsedBody.step_hours).toBe(1.0)

    fetchSpy.mockResolvedValueOnce(makeErrorResponse({ detail: 'Environment not found' }, 404))
    await expect(
      runRailRegenEss('tok-rail', {
        environment_id: 9999,
        traction_demand_kw: [500, 1200, 1400, 700],
        regen_braking_kw: [150, 400, 450, 200],
        import_price_eur_per_kwh: 0.1,
        capacity_kwh: 1500,
        p_charge_max_kw: 1000,
        p_discharge_max_kw: 1000,
      }),
    ).rejects.toThrow(ApiError)
  })
})
