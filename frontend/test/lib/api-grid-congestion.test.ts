import { afterEach, describe, expect, it, vi } from 'vitest'

import {
  runCablePoolingStudy,
  runFeederHostingStudy,
  runGopacsAtr85Study,
} from '@/lib/api'

function makeOkResponse(body: unknown, status = 200): Response {
  return {
    ok: true,
    status,
    statusText: 'OK',
    json: () => Promise.resolve(body),
  } as unknown as Response
}

describe('grid congestion API client', () => {
  afterEach(() => vi.restoreAllMocks())

  it('POSTs feeder hosting study with Bearer token and JSON body', async () => {
    const mockFetch = vi.fn().mockResolvedValue(
      makeOkResponse({
        baseline_delta: {
          pv_hosting_uplift_kw: 42.5,
          energy_reconciled: true,
        },
      }),
    )
    vi.stubGlobal('fetch', mockFetch)

    const payload = {
      environment_id: 7,
      feeder: {
        v_nom_kv: 0.4,
        buses: [
          { id: 'SUB', is_slack: true },
          { id: 'B1', p_load_kw: 10 },
        ],
        branches: [
          {
            id: 'L1',
            from_bus: 'SUB',
            to_bus: 'B1',
            r_ohm: 0.05,
            x_ohm: 0.02,
            i_max_a: 250,
          },
        ],
      },
      profiles: {
        bus_pv_kw: { B1: [0, 30, 50] },
      },
      volt_var_enabled: true,
    }

    const res = await runFeederHostingStudy('jwt-token-1', payload)

    const [url, options] = mockFetch.mock.calls[0] as [string, RequestInit]
    expect(url).toContain('/grid-congestion/feeder-hosting')
    expect(options.method).toBe('POST')
    expect((options.headers as Record<string, string>)['Authorization']).toBe(
      'Bearer jwt-token-1',
    )
    expect(JSON.parse(options.body as string)).toEqual(payload)
    expect(res.baseline_delta.pv_hosting_uplift_kw).toBe(42.5)
  })

  it('POSTs GOPACS IDCONS & ATR85 study with Bearer token', async () => {
    const mockFetch = vi.fn().mockResolvedValue(
      makeOkResponse({
        all_reconciled: true,
        baseline_delta: {
          dso_cost_vs_art13_only_savings_eur: 185.0,
        },
      }),
    )
    vi.stubGlobal('fetch', mockFetch)

    const payload = {
      congested_zone_id: 'NL-EAST',
      art13_compensation_eur_per_mwh: 130,
      idcons_mtus: [
        {
          mtu_id: '12:00',
          congestion_direction: 'over_injection' as const,
          required_relief_mw: 2.0,
          orders: [
            {
              order_id: 'B1',
              zone_id: 'NL-EAST',
              side: 'buy' as const,
              volume_mw: 2.0,
              price_eur_per_mwh: 25,
            },
            {
              order_id: 'S1',
              zone_id: 'NL-WEST',
              side: 'sell' as const,
              volume_mw: 2.0,
              price_eur_per_mwh: 45,
            },
          ],
        },
      ],
    }

    const res = await runGopacsAtr85Study('jwt-token-2', payload)

    const [url, options] = mockFetch.mock.calls[0] as [string, RequestInit]
    expect(url).toContain('/grid-congestion/gopacs-atr85')
    expect(options.method).toBe('POST')
    expect((options.headers as Record<string, string>)['Authorization']).toBe(
      'Bearer jwt-token-2',
    )
    expect(JSON.parse(options.body as string)).toEqual(payload)
    expect(res.baseline_delta.dso_cost_vs_art13_only_savings_eur).toBe(185.0)
  })

  it('POSTs hybrid cable pooling study with Bearer token', async () => {
    const mockFetch = vi.fn().mockResolvedValue(
      makeOkResponse({
        baseline_delta: {
          recovered_curtailment_mwh: 1.4,
          net_revenue_delta_eur: 210.5,
          all_conserved: true,
        },
      }),
    )
    vi.stubGlobal('fetch', mockFetch)

    const payload = {
      environment_id: 3,
      pv_dc_kw: [0, 400, 750, 300],
      wind_ac_kw: [200, 220, 240, 280],
      grid_export_limit_kw: 500,
      export_price_eur_per_kwh: [0.06, -0.02, 0.04, 0.14],
      bess_coupling: 'dc' as const,
      bess_energy_kwh: 1000,
      bess_power_kw: 350,
    }

    const res = await runCablePoolingStudy('jwt-token-3', payload)

    const [url, options] = mockFetch.mock.calls[0] as [string, RequestInit]
    expect(url).toContain('/grid-congestion/cable-pooling')
    expect(options.method).toBe('POST')
    expect((options.headers as Record<string, string>)['Authorization']).toBe(
      'Bearer jwt-token-3',
    )
    expect(JSON.parse(options.body as string)).toEqual(payload)
    expect(res.baseline_delta.recovered_curtailment_mwh).toBe(1.4)
  })
})
