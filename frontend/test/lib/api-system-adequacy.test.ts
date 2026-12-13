import { afterEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from '@/lib/api/core'
import {
  computeElccSynergy,
  computeLdesDunkelflaute,
  computeTelemetryIntegrity,
  computeWindIec61400,
  type ElccSynergyRequest,
  type LdesDunkelflauteRequest,
  type TelemetryIntegrityRequest,
  type WindIec61400Request,
} from '@/lib/api/system-adequacy'

function mockJsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

describe('system-adequacy API client', () => {
  afterEach(() => {
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
  })

  it('posts ELCC synergy request with Bearer token and forwards AbortSignal', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      mockJsonResponse({ portfolio_elcc_mw: 18.4, synergy_bonus_mw: 2.1 }),
    )
    vi.stubGlobal('fetch', fetchMock)

    const controller = new AbortController()
    const payload: ElccSynergyRequest = {
      load_mw: [75, 82, 91, 88],
      units: [{ capacity_mw: 95, forced_outage_rate: 0.08 }],
      pv_profile_mw: [0, 12, 18, 4],
      bess: { power_mw: 10, energy_mwh: 40 },
      country_code: 'NL',
    }

    const res = await computeElccSynergy('tok-elcc', payload, controller.signal)
    expect(res.portfolio_elcc_mw).toBe(18.4)
    expect(fetchMock).toHaveBeenCalledTimes(1)
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit]
    expect(url).toContain('/system-adequacy/elcc-synergy')
    expect(init.method).toBe('POST')
    expect(init.signal).toBe(controller.signal)
    expect((init.headers as Record<string, string>).Authorization).toBe('Bearer tok-elcc')
    expect(JSON.parse(String(init.body))).toEqual(payload)
  })

  it('posts multi-week LDES Dunkelflaute payload to /system-adequacy/ldes-dunkelflaute', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      mockJsonResponse({ technology: 'phs', global_energy_balance_error_mwh: 0 }),
    )
    vi.stubGlobal('fetch', fetchMock)

    const payload: LdesDunkelflauteRequest = {
      technology: 'phs',
      prices_eur_per_mwh: [40, 180, 220, 60],
      p_charge_max_mw: 25,
      p_discharge_max_mw: 25,
      volume_max_m3: 1_200_000,
      head_min_m: 180,
      compare_4h_bess: true,
    }

    const res = await computeLdesDunkelflaute('tok-ldes', payload)
    expect(res.technology).toBe('phs')
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit]
    expect(url).toContain('/system-adequacy/ldes-dunkelflaute')
    expect(init.method).toBe('POST')
    expect(JSON.parse(String(init.body))).toEqual(payload)
  })

  it('posts IEC 61400 wind yield request using timestep_hours and include_timeseries', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      mockJsonResponse({ all_reconciled: true, betz_compliant: true, net_energy_kwh: 12000 }),
    )
    vi.stubGlobal('fetch', fetchMock)

    const payload: WindIec61400Request = {
      wind_speeds_m_s: [5, 7, 9, 11],
      power_curve: [
        [0, 0],
        [3, 0],
        [12, 3000],
      ],
      timestep_hours: 1,
      turbine_count: 2,
      rotor_diameter_m: 126,
      include_timeseries: true,
    }

    const res = await computeWindIec61400('tok-wind', payload)
    expect(res.all_reconciled).toBe(true)
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit]
    expect(url).toContain('/system-adequacy/wind-iec61400')
    expect(JSON.parse(String(init.body)).timestep_hours).toBe(1)
    expect(JSON.parse(String(init.body)).include_timeseries).toBe(true)
  })

  it('posts telemetry integrity payload and surfaces ApiError on 422', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      mockJsonResponse({ detail: 'e_bess_init_kwh cannot be supplied without e_bess_kwh' }, 422),
    )
    vi.stubGlobal('fetch', fetchMock)

    const payload: TelemetryIntegrityRequest = {
      p_grid_kw: [50, 52, 49, 48],
      p_load_kw: [50, 52, 49, 48],
    }

    await expect(computeTelemetryIntegrity('tok-tel', payload)).rejects.toBeInstanceOf(ApiError)
    const [url] = fetchMock.mock.calls[0] as [string, RequestInit]
    expect(url).toContain('/system-adequacy/telemetry-integrity')
  })
})
