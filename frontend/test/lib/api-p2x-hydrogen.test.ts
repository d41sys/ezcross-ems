import { afterEach, describe, expect, it, vi } from 'vitest'

import {
  ApiError,
  evaluateHydrogenRefuelingStation,
  evaluateHydrogenValueChain,
  evaluatePowerToGasBlending,
  type HydrogenRefuelingStationRequest,
  type HydrogenValueChainRequest,
  type PowerToGasBlendingRequest,
} from '@/lib/api'

function makeJsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

describe('P2X hydrogen API client', () => {
  afterEach(() => {
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
  })

  it('POSTs value-chain payload with Bearer token and returns parsed response', async () => {
    const mockBody = {
      all_reconciled: true,
      summary: { net_lcoh_eur_per_kg: 4.12, rfnbo_compliant: true },
      baseline_delta: { baseline_label: 'Unconstrained grid-powered electrolysis', lcoh_delta_eur_per_kg: -1.85 },
      hydrated_from_environment: null,
    }
    const mockFetch = vi.fn().mockResolvedValue(makeJsonResponse(mockBody))
    vi.stubGlobal('fetch', mockFetch)

    const payload: HydrogenValueChainRequest = {
      available_power_kw: [500, 1000, 1500, 1200],
      rated_capacity_kw: 2000,
      technology: 'PEM',
      environment_id: 12,
    }

    const res = await evaluateHydrogenValueChain('jwt-token-123', payload)
    expect(res).toEqual(mockBody)

    const [url, init] = mockFetch.mock.calls[0] as [string, RequestInit]
    expect(url).toMatch(/\/p2x-hydrogen\/value-chain$/)
    expect(init.method).toBe('POST')
    expect((init.headers as Record<string, string>).Authorization).toBe('Bearer jwt-token-123')
    expect(JSON.parse(String(init.body))).toEqual(payload)
  })

  it('POSTs gas-blending payload with L_gas spec and positive P2G capacities', async () => {
    const mockBody = {
      metadata: { grid_spec: 'L_gas', binding_blend_constraint: 'wobbe_min' },
      kpis: { net_savings_eur: 145.2, all_constraints_compliant: true },
      timeseries: {},
      hydrated_from_environment: null,
    }
    const mockFetch = vi.fn().mockResolvedValue(makeJsonResponse(mockBody))
    vi.stubGlobal('fetch', mockFetch)

    const payload: PowerToGasBlendingRequest = {
      elec_price_eur_per_kwh: [-0.01, 0.02, 0.08, 0.01],
      gas_demand_kw_th: [1200, 1200, 1200, 1200],
      gas_price_eur_per_kwh_th: 0.055,
      grid_spec: 'L_gas',
      p_elec_max_kw: 1500,
      p_sabatier_h2_max_kw: 800,
    }

    const res = await evaluatePowerToGasBlending('jwt-token-456', payload)
    expect(res).toEqual(mockBody)

    const [url, init] = mockFetch.mock.calls[0] as [string, RequestInit]
    expect(url).toMatch(/\/p2x-hydrogen\/gas-blending$/)
    expect(init.method).toBe('POST')
    expect((init.headers as Record<string, string>).Authorization).toBe('Bearer jwt-token-456')
    expect(JSON.parse(String(init.body))).toEqual(payload)
  })

  it('POSTs refueling-station payload including storage_terminal_min_kg and surfaces ApiError on 422', async () => {
    const mockFetch = vi
      .fn()
      .mockResolvedValueOnce(
        makeJsonResponse({
          compliance: { afir_compliant: true, rfnbo_compliant: true },
          baseline_delta: { cost_savings_eur: 310.5 },
          hydrated_from_environment: null,
        }),
      )
      .mockResolvedValueOnce(
        makeJsonResponse({ detail: 'At least one positive refueling demand value is required' }, 422),
      )
    vi.stubGlobal('fetch', mockFetch)

    const payload: HydrogenRefuelingStationRequest = {
      h35_demand_kg: [20, 25, 30, 20],
      h70_demand_kg: [15, 20, 25, 15],
      electricity_price_eur_per_kwh: [0.02, 0.05, 0.12, 0.03],
      storage_terminal_min_kg: 620,
    }

    const ok = await evaluateHydrogenRefuelingStation('jwt-token-789', payload)
    expect(ok.compliance.afir_compliant).toBe(true)

    const [url, init] = mockFetch.mock.calls[0] as [string, RequestInit]
    expect(url).toMatch(/\/p2x-hydrogen\/refueling-station$/)
    expect(JSON.parse(String(init.body))).toMatchObject({ storage_terminal_min_kg: 620 })

    await expect(
      evaluateHydrogenRefuelingStation('jwt-token-789', {
        ...payload,
        h35_demand_kg: [0, 0, 0, 0],
        h70_demand_kg: [0, 0, 0, 0],
      }),
    ).rejects.toBeInstanceOf(ApiError)
  })
})
