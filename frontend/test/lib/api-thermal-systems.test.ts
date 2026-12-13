import { afterEach, describe, expect, it, vi } from 'vitest'

import {
  ApiError,
  evaluateAtesSeasonal,
  evaluateBivalentHybridHp,
  evaluateChpSystem,
  evaluateStratifiedTes,
} from '@/lib/api'

function mockJsonResponse(status: number, body: unknown, ok = true): Response {
  return {
    ok,
    status,
    statusText: ok ? 'OK' : 'Error',
    json: () => Promise.resolve(body),
  } as unknown as Response
}

describe('thermal-systems API client', () => {
  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('POSTs to /thermal-systems/chp-system with Bearer token and exact payload', async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValue(mockJsonResponse(200, { energy_reconciled: true }))
    vi.stubGlobal('fetch', fetchMock)

    const payload = {
      heat_demand_kw: [5000, 6000, 7000, 6500],
      elec_demand_kw: [2500, 3000, 3500, 3200],
      elec_price_eur_per_kwh: 0.14,
      p_rated_kw: 4500,
    }
    const res = await evaluateChpSystem('jwt-chp', payload)
    expect(res.energy_reconciled).toBe(true)

    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit]
    expect(url).toContain('/api/v1/thermal-systems/chp-system')
    expect(init.method).toBe('POST')
    expect((init.headers as Record<string, string>)['Authorization']).toBe('Bearer jwt-chp')
    expect(JSON.parse(init.body as string)).toEqual(payload)
  })

  it('POSTs to /thermal-systems/bivalent-hybrid-hp preserving exact outdoor_temp_c and step_hours keys', async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValue(mockJsonResponse(200, { comparison: { price_optimal_dominates_all: true } }))
    vi.stubGlobal('fetch', fetchMock)

    const payload = {
      outdoor_temp_c: [-4, -2, 1, 3],
      heat_demand_kw: [7.5, 6.8, 5.5, 4.9],
      hp_rated_thermal_kw: 6,
      boiler_rated_thermal_kw: 24,
      elec_import_price_eur_per_kwh: 0.22,
      gas_price_eur_per_kwh: 0.11,
      step_hours: 1,
    }
    await evaluateBivalentHybridHp('jwt-hp', payload)

    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit]
    expect(url).toContain('/api/v1/thermal-systems/bivalent-hybrid-hp')
    const sent = JSON.parse(init.body as string) as Record<string, unknown>
    expect(sent).toHaveProperty('outdoor_temp_c')
    expect(sent).toHaveProperty('elec_import_price_eur_per_kwh')
    expect(sent).toHaveProperty('step_hours', 1)
  })

  it('POSTs to /thermal-systems/stratified-tes preserving exact num_nodes and volume_l keys', async () => {
    const fetchMock = vi.fn().mockResolvedValue(mockJsonResponse(200, { num_nodes: 8 }))
    vi.stubGlobal('fetch', fetchMock)

    const payload = {
      q_discharge_kw: [1.0, 2.0, 2.5, 1.5],
      num_nodes: 8,
      volume_l: 500,
    }
    const res = await evaluateStratifiedTes('jwt-tes', payload)
    expect(res.num_nodes).toBe(8)

    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit]
    expect(url).toContain('/api/v1/thermal-systems/stratified-tes')
    const sent = JSON.parse(init.body as string) as Record<string, unknown>
    expect(sent).toHaveProperty('num_nodes', 8)
    expect(sent).not.toHaveProperty('n_nodes')
  })

  it('POSTs to /thermal-systems/ates-seasonal preserving step_hours and propagates ApiError', async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(mockJsonResponse(200, { conservation: { all_conserved: true } }))
      .mockResolvedValueOnce(mockJsonResponse(404, { detail: 'Environment 999 not found' }, false))
    vi.stubGlobal('fetch', fetchMock)

    const payload = {
      heating_demand_kw: [400, 200, 20, 350],
      cooling_demand_kw: [10, 80, 240, 20],
      ambient_temp_c: [3, 12, 20, 6],
      step_hours: 730,
      electricity_import_price_eur_per_kwh: 0.22,
      electricity_export_price_eur_per_kwh: 0.07,
    }
    const res = await evaluateAtesSeasonal('jwt-ates', payload)
    expect(res.conservation.all_conserved).toBe(true)

    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit]
    expect(url).toContain('/api/v1/thermal-systems/ates-seasonal')
    const sent = JSON.parse(init.body as string) as Record<string, unknown>
    expect(sent).toHaveProperty('step_hours', 730)
    expect(sent).not.toHaveProperty('dt_hours')

    await expect(
      evaluateAtesSeasonal('jwt-ates', { ...payload, environment_id: 999 }),
    ).rejects.toBeInstanceOf(ApiError)
  })
})
