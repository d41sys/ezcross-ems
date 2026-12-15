import { beforeEach, describe, expect, it, vi } from 'vitest'

const apiFetchMock = vi.hoisted(() => vi.fn())

vi.mock('@/lib/api/core', () => ({
  apiFetch: apiFetchMock,
}))

import {
  evaluateChillerTes,
  evaluateColdChainDr,
  evaluateDatacenterFlex,
  evaluateIndustrialBatchDr,
} from '@/lib/api/ci-flexibility'

describe('C&I flexibility API client', () => {
  beforeEach(() => {
    apiFetchMock.mockReset()
  })

  it('posts industrial batch DR payload with EUR/MWh price units and token', async () => {
    const controller = new AbortController()
    const mockRes = { net_dr_value_eur: 42.5, energy_reconciled: true, cost_reconciled: true }
    apiFetchMock.mockResolvedValue(mockRes)

    const payload = {
      dt_hours: 1,
      electricity_price_eur_per_mwh: [40, 60, 120, 50],
      jobs: [{ job_id: 'mix', duration_steps: 1, power_kw: 40, release_step: 0, deadline_step: 4 }],
    }
    const res = await evaluateIndustrialBatchDr('jwt-token', payload, { signal: controller.signal })

    expect(res).toEqual(mockRes)
    expect(apiFetchMock).toHaveBeenCalledWith('/ci-flexibility/industrial-batch-dr', {
      method: 'POST',
      token: 'jwt-token',
      body: JSON.stringify(payload),
      signal: controller.signal,
    })
  })

  it('posts cold-chain DR payload with t_ambient_c and step_hours keys', async () => {
    const mockRes = { kpis: { cost_dominance_verified: true, flexible_haccp_compliance_pct: 100 } }
    apiFetchMock.mockResolvedValue(mockRes)

    const payload = {
      step_hours: 1,
      t_ambient_c: [18, 22, 26, 20],
      import_price_eur_per_kwh: [0.08, 0.25, 0.35, 0.12],
      c_air_kwh_per_k: 30,
      c_product_kwh_per_k: 400,
      ua_wall_kw_per_k: 2.2,
      ua_air_product_kw_per_k: 12,
      q_cool_max_kw: 220,
      t_product_min_c: -22,
      t_product_max_c: -18,
      refrigerant: 'co2_r744' as const,
    }
    const res = await evaluateColdChainDr('jwt-token', payload)

    expect(res).toEqual(mockRes)
    expect(apiFetchMock).toHaveBeenCalledWith('/ci-flexibility/cold-chain-dr', {
      method: 'POST',
      token: 'jwt-token',
      body: JSON.stringify(payload),
      signal: undefined,
    })
  })

  it('posts datacenter flexibility payload with workload shifting and waste-heat config', async () => {
    const mockRes = { all_reconciled: true, waste_heat_revenue_eur: 115.2 }
    apiFetchMock.mockResolvedValue(mockRes)

    const payload = {
      dt_hours: 1,
      base_it_kw: [150, 160, 180, 155],
      ambient_temp_c: [14, 18, 22, 16],
      electricity_price_eur_per_kwh: [0.08, 0.22, 0.31, 0.11],
      enable_waste_heat_recovery: true,
      heat_price_eur_per_kwh: 0.045,
    }
    const res = await evaluateDatacenterFlex('jwt-token', payload)

    expect(res).toEqual(mockRes)
    expect(apiFetchMock).toHaveBeenCalledWith('/ci-flexibility/datacenter-flex', {
      method: 'POST',
      token: 'jwt-token',
      body: JSON.stringify(payload),
      signal: undefined,
    })
  })

  it('posts chiller cooling TES payload with step_hours and chiller.q_max_kw_th', async () => {
    const mockRes = { delta: { cost_savings_eur: 68.4 }, config: { rated_eseer: 5.1 } }
    apiFetchMock.mockResolvedValue(mockRes)

    const payload = {
      step_hours: 1,
      cooling_demand_kw_th: [80, 180, 260, 110],
      ambient_temp_c: [18, 24, 30, 21],
      import_price_eur_per_kwh: [0.07, 0.21, 0.34, 0.12],
      chiller: { q_max_kw_th: 350, cop_nominal: 4.5 },
      tes: { storage_type: 'ice' as const, capacity_kwh_th: 600 },
    }
    const res = await evaluateChillerTes('jwt-token', payload)

    expect(res).toEqual(mockRes)
    expect(apiFetchMock).toHaveBeenCalledWith('/ci-flexibility/chiller-tes', {
      method: 'POST',
      token: 'jwt-token',
      body: JSON.stringify(payload),
      signal: undefined,
    })
  })
})
