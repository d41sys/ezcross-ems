import { afterEach, describe, expect, it, vi } from 'vitest'

import {
  evaluateOffshoreHybridPark,
  evaluateSmelterEafInterruptible,
  optimizeKilnTmpPortfolio,
  type KilnTmpPortfolioRequest,
  type OffshoreHybridParkRequest,
  type SmelterEafInterruptibleRequest,
} from '@/lib/api'

const mockFetch = vi.fn<typeof fetch>()

describe('heavy-industry-offshore API client', () => {
  afterEach(() => {
    vi.restoreAllMocks()
    mockFetch.mockReset()
  })

  it('POSTs kiln-tmp portfolio payload with bearer token', async () => {
    const responseBody = {
      status: 'optimal',
      horizon_steps: 4,
      dt_h: 1.0,
      feeder_cap_binding: false,
      duality_gap_bound_eur: 0,
      lagrange_multiplier_eur_per_mwh_th: 0,
      tmp: { optimized: {}, baseline: {} },
      kiln: { optimized: {}, baseline: {} },
      plant: { optimized: {}, baseline: {} },
      kpis: { cost_savings_eur: 420.5 },
      hydrated_from_environment: null,
    }
    vi.stubGlobal(
      'fetch',
      mockFetch.mockResolvedValueOnce(
        new Response(JSON.stringify(responseBody), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        }),
      ),
    )

    const payload: KilnTmpPortfolioRequest = {
      electricity_prices_eur_per_mwh: [30, 40, 120, 80],
      gas_prices_eur_per_mwh: 42,
      dt_h: 1.0,
      tmp: { chest_max_adt: 300 },
      kiln: { dry_mass_tonnes: 100 },
    }
    const result = await optimizeKilnTmpPortfolio(payload, 'jwt-token-1')

    expect(result.kpis.cost_savings_eur).toBe(420.5)
    expect(mockFetch).toHaveBeenCalledTimes(1)
    const [url, init] = mockFetch.mock.calls[0]
    expect(String(url)).toContain('/heavy-industry-offshore/kiln-tmp-portfolio')
    expect(init?.method).toBe('POST')
    expect((init?.headers as Record<string, string>).Authorization).toBe('Bearer jwt-token-1')
    expect(JSON.parse(String(init?.body))).toEqual(payload)
  })

  it('POSTs smelter-eaf interruptible payload with bearer token and optional abort signal', async () => {
    const responseBody = {
      smelter: null,
      smelter_headroom: null,
      eaf: null,
      portfolio_kpis: { net_cost_savings_eur: 15200 },
      hydrated_from_environment: null,
    }
    vi.stubGlobal(
      'fetch',
      mockFetch.mockResolvedValueOnce(
        new Response(JSON.stringify(responseBody), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        }),
      ),
    )

    const controller = new AbortController()
    const payload: SmelterEafInterruptibleRequest = {
      eaf: {
        electricity_prices_eur_per_mwh: [20, 90, 140, 30],
        dt_hours: 1.0,
        target_heats: 1,
      },
    }
    const result = await evaluateSmelterEafInterruptible(payload, 'jwt-token-2', controller.signal)

    expect(result.portfolio_kpis.net_cost_savings_eur).toBe(15200)
    const [url, init] = mockFetch.mock.calls[0]
    expect(String(url)).toContain('/heavy-industry-offshore/smelter-eaf-interruptible')
    expect(init?.signal).toBe(controller.signal)
    expect((init?.headers as Record<string, string>).Authorization).toBe('Bearer jwt-token-2')
  })

  it('POSTs offshore-hybrid-park payload with environment_id hydration', async () => {
    const responseBody = {
      generation: {},
      cable: {},
      baseline: {},
      dispatch: {},
      h2_buffer_dispatch: null,
      economics: { net_revenue_gain_eur: 88000, baseline_dominance_verified: true },
      hydrated_from_environment: {
        environment_id: 7,
        environment_name: 'North Sea',
        country: 'NL',
        kw_to_mw_factor: 0.001,
        applied_fields: { 'generation.fpv_dc_capacity_mw': 40 },
        notes: [],
      },
    }
    vi.stubGlobal(
      'fetch',
      mockFetch.mockResolvedValueOnce(
        new Response(JSON.stringify(responseBody), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        }),
      ),
    )

    const payload: OffshoreHybridParkRequest = {
      environment_id: 7,
      generation: { wind_speed_m_s: [10, 12, 11, 9], wind_rated_mw: 200 },
      cable: {
        technology: 'hvac',
        voltage_kv: 220,
        cable_length_km: 50,
        rated_current_a: 700,
        resistance_ohm_per_km: 0.03,
      },
      spot_price_eur_per_mwh: [40, 55, 85, 30],
    }
    const result = await evaluateOffshoreHybridPark(payload, 'jwt-token-3')

    expect(result.economics.net_revenue_gain_eur).toBe(88000)
    expect(result.hydrated_from_environment?.kw_to_mw_factor).toBe(0.001)
    const [url, init] = mockFetch.mock.calls[0]
    expect(String(url)).toContain('/heavy-industry-offshore/offshore-hybrid-park')
    expect(init?.method).toBe('POST')
  })
})
