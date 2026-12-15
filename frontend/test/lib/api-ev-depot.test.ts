import { afterEach, describe, expect, it, vi } from 'vitest'

import { ApiError } from '@/lib/api/core'
import {
  simulateEvDepot,
  sizeAfirBooster,
  type AfirBoosterSizingRequest,
  type EvDepotSimulationRequest,
} from '@/lib/api/ev-depot'

afterEach(() => {
  vi.restoreAllMocks()
})

describe('ev-depot API client', () => {
  it('posts V1G/V2G depot simulation payloads with exact session keys and auth header', async () => {
    const mockResponse = {
      hydration: {
        data_source: 'user_input',
        environment_id: null,
        environment_name: null,
        ev_charger_count: 0,
        ev_charger_total_kw: 0,
        battery_count: 0,
        battery_capacity_kwh: 0,
        battery_power_kw: 0,
        lec_transformer_capacity_kw: null,
        hydration_notes: [],
      },
      baseline_strategy: 'uncontrolled',
      smart_strategy: 'price_v2g',
      horizon_steps: 24,
      timestep_hours: 1,
      p_site_max_kw: Array(24).fill(100),
      base_load_kw: Array(24).fill(20),
      price_eur_per_kwh: Array(24).fill(0.25),
      baseline: { peak_total_site_load_kw: 98 },
      smart: { peak_total_site_load_kw: 72 },
      comparison: {
        peak_reduction_kw: 26,
        peak_reduction_pct: 26.5,
        peak_fleet_reduction_kw: 26,
        peak_fleet_reduction_pct: 33.3,
        cost_savings_eur: 18.4,
        cost_savings_pct: 19.2,
        unserved_energy_reduction_kwh: 0,
        fulfillment_gain_pct: 0,
        baseline_site_cap_respected: true,
        smart_site_cap_respected: true,
        both_energy_reconciled: true,
      },
      energy_reconciled: true,
      site_cap_respected: true,
    }

    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
      new Response(JSON.stringify(mockResponse), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      }),
    )

    const payload: EvDepotSimulationRequest = {
      horizon_steps: 24,
      timestep_hours: 1.0,
      strategy: 'price_v2g',
      v2g_enabled: true,
      p_site_max_kw: 100,
      sessions: [
        {
          session_id: 'van-01',
          battery_capacity_kwh: 64,
          arrival_soc: 0.4,
          target_soc: 0.85,
          p_charge_max_kw: 22,
          p_v2g_max_kw: 11,
          arrival_step: 8,
          departure_step: 20,
        },
      ],
    }

    const result = await simulateEvDepot('jwt-token-123', payload)
    expect(result.comparison.cost_savings_eur).toBe(18.4)
    expect(fetchSpy).toHaveBeenCalledTimes(1)

    const [url, init] = fetchSpy.mock.calls[0]
    expect(String(url)).toContain('/api/v1/ev-depot/simulate')
    expect(init?.method).toBe('POST')
    expect((init?.headers as Record<string, string>)?.Authorization).toBe('Bearer jwt-token-123')
    const sentBody = JSON.parse(String(init?.body))
    expect(sentBody.sessions[0]).toMatchObject({
      session_id: 'van-01',
      arrival_soc: 0.4,
      p_v2g_max_kw: 11,
    })
    expect(sentBody.sessions[0]).not.toHaveProperty('initial_soc')
    expect(sentBody.sessions[0]).not.toHaveProperty('p_discharge_max_kw')
  })

  it('posts AFIR booster sizing payloads and returns baseline delta', async () => {
    const mockResponse = {
      hydration: { data_source: 'user_input', hydration_notes: [] },
      horizon_steps: 12,
      dt_hours: 1,
      charging_demand_kw: [100, 500],
      grid_import_cap_kw: [400, 400],
      baseline_delta: {
        grid_only_unserved_kwh: 100,
        booster_unserved_kwh: 0,
        unserved_energy_avoided_kwh: 100,
        grid_only_peak_import_kw: 400,
        booster_peak_import_kw: 380,
        peak_grid_import_avoided_kw: 20,
        avoided_grid_upgrade_kw: 100,
        horizon_total_savings_eur: 510,
        horizon_peak_demand_savings_eur: 0,
        horizon_shortage_savings_eur: 500,
        annual_operational_savings_eur: 12000,
        bess_capex_eur: 95000,
        avoided_grid_upgrade_pv_eur: 50000,
        total_npv_eur: 42000,
        simple_payback_years: 3.75,
        discounted_payback_years: 4.5,
        afir_compliant_without_booster: false,
        afir_compliant_with_booster: true,
        afir_unlocked_by_booster: true,
        milestone_year: 2027,
      },
    }

    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
      new Response(JSON.stringify(mockResponse), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      }),
    )

    const payload: AfirBoosterSizingRequest = {
      charging_demand_kw: [100, 500],
      dt_hours: 1.0,
      grid_import_cap_kw: 400,
      spot_price_eur_per_kwh: [0.15, 0.35],
      auto_size_bess: true,
      corridor_tier: 'ten_t_core',
      milestone_year: 2027,
      ldv_chargers_kw: [300, 300],
    }

    const result = await sizeAfirBooster('jwt-token-456', payload)
    expect(result.baseline_delta.afir_unlocked_by_booster).toBe(true)
    expect(result.baseline_delta.unserved_energy_avoided_kwh).toBe(100)

    const [url, init] = fetchSpy.mock.calls[0]
    expect(String(url)).toContain('/api/v1/ev-depot/afir-booster-sizing')
    expect(init?.method).toBe('POST')
    expect((init?.headers as Record<string, string>)?.Authorization).toBe('Bearer jwt-token-456')
  })

  it('propagates ApiError on HTTP 404 or 422', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
      new Response(JSON.stringify({ detail: 'Environment 999 not found' }), {
        status: 404,
        headers: { 'Content-Type': 'application/json' },
      }),
    )

    await expect(
      simulateEvDepot('jwt-token', {
        environment_id: 999,
        horizon_steps: 8,
        p_site_max_kw: 100,
        sessions: [
          {
            session_id: 's1',
            battery_capacity_kwh: 60,
            arrival_soc: 0.3,
            target_soc: 0.8,
            p_charge_max_kw: 11,
            arrival_step: 0,
            departure_step: 8,
          },
        ],
      }),
    ).rejects.toThrowError(ApiError)
  })
})
