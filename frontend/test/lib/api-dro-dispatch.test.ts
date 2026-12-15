import { beforeEach, describe, expect, it, vi } from 'vitest'

const apiFetchMock = vi.hoisted(() => vi.fn())

vi.mock('@/lib/api/core', () => ({
  apiFetch: apiFetchMock,
  apiFetchBlob: vi.fn(),
}))

import {
  DEFAULT_FRONTIER_RADII_KWH,
  SAMPLE_DRO_BRP_PRESET,
  getDroRadiusFrontier,
  solveDroDispatch,
} from '@/lib/api/dro-dispatch'

describe('dro-dispatch API client', () => {
  beforeEach(() => {
    apiFetchMock.mockReset()
  })

  it('posts to /dro-dispatch/solve with auth token and JSON payload', async () => {
    const fakeResponse = {
      status: 'optimal',
      data_source: 'sample_preset',
      environment_id: null,
      hydration_notes: [],
      wasserstein_radius_kwh: 15.0,
      baseline_delta: {
        da_hedge_shift_kwh: 18.4,
        price_of_robustness_eur: 1.9,
        all_physics_bounds_respected: true,
      },
    }
    apiFetchMock.mockResolvedValue(fakeResponse)

    const result = await solveDroDispatch('jwt-token', SAMPLE_DRO_BRP_PRESET)

    expect(apiFetchMock).toHaveBeenCalledTimes(1)
    expect(apiFetchMock).toHaveBeenCalledWith('/dro-dispatch/solve', {
      method: 'POST',
      token: 'jwt-token',
      body: JSON.stringify(SAMPLE_DRO_BRP_PRESET),
      cache: 'no-store',
    })
    expect(result).toEqual(fakeResponse)
  })

  it('posts to /dro-dispatch/radius-frontier with radii_kwh and optional environment_id', async () => {
    const fakeFrontier = {
      status: 'optimal',
      data_source: 'database_environment_with_user_scenarios',
      environment_id: 7,
      recommended_radius_kwh: 10.0,
      monotonicity_verified: true,
      points: [],
    }
    apiFetchMock.mockResolvedValue(fakeFrontier)

    const { wasserstein_radius_kwh: _radius, ...basePreset } = SAMPLE_DRO_BRP_PRESET
    const payload = {
      ...basePreset,
      environment_id: 7,
      radii_kwh: DEFAULT_FRONTIER_RADII_KWH,
    }
    const result = await getDroRadiusFrontier('jwt-token', payload)

    expect(apiFetchMock).toHaveBeenCalledWith('/dro-dispatch/radius-frontier', {
      method: 'POST',
      token: 'jwt-token',
      body: JSON.stringify(payload),
      cache: 'no-store',
    })
    expect(result).toEqual(fakeFrontier)
  })

  it('ships a well-formed 24-hour labelled sample preset with probabilities summing to 1', () => {
    expect(SAMPLE_DRO_BRP_PRESET.is_sample_preset).toBe(true)
    const probSum = SAMPLE_DRO_BRP_PRESET.scenarios.reduce((acc, s) => acc + s.probability, 0)
    expect(probSum).toBeCloseTo(1.0, 9)
    for (const scen of SAMPLE_DRO_BRP_PRESET.scenarios) {
      expect(scen.demand_kw).toHaveLength(24)
      expect(scen.pv_kw).toHaveLength(24)
    }
    expect(SAMPLE_DRO_BRP_PRESET.da_import_price_eur_per_kwh).toHaveLength(24)
    expect(SAMPLE_DRO_BRP_PRESET.imb_deficit_price_eur_per_kwh).toHaveLength(24)
    expect(SAMPLE_DRO_BRP_PRESET.imb_surplus_price_eur_per_kwh).toHaveLength(24)
  })
})
