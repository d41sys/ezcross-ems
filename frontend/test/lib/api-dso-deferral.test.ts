import { beforeEach, describe, expect, it, vi } from 'vitest'

const apiFetchMock = vi.hoisted(() => vi.fn())

vi.mock('@/lib/api/core', () => ({
  apiFetch: apiFetchMock,
  apiFetchBlob: vi.fn(),
}))

import {
  runDynamicLineRating,
  runPowerQualityHarmonics,
  runSubstationDeferral,
} from '@/lib/api/dso-deferral'

describe('DSO deferral, DLR, and harmonics API client', () => {
  beforeEach(() => {
    apiFetchMock.mockReset()
  })

  it('posts substation deferral payloads with Bearer token', async () => {
    const mockResponse = {
      deferral: { years_deferred: 3 },
      delta: { year_0_peak_mw_reduction: 4.5 },
    }
    apiFetchMock.mockResolvedValue(mockResponse)

    const payload = {
      environment_id: 7,
      load_mw: [15, 20, 28, 22],
      economics: { upgrade_capex_eur: 5_000_000 },
      include_timeseries: true,
    }
    const result = await runSubstationDeferral('jwt-token', payload)

    expect(apiFetchMock).toHaveBeenCalledWith('/dso-deferral/substation-deferral', {
      method: 'POST',
      token: 'jwt-token',
      body: JSON.stringify(payload),
    })
    expect(result).toBe(mockResponse)
  })

  it('posts dynamic line rating payloads with exact field names', async () => {
    const mockResponse = {
      curtailment_avoided_mwh: 142.5,
      dlr_uplift_ratio: { mean: 1.32 },
    }
    apiFetchMock.mockResolvedValue(mockResponse)

    const payload = {
      conductor: 'drake_795_acsr' as const,
      voltage_kv: 110,
      ambient_temp_c: [8, 10, 12, 9],
      wind_speed_m_per_s: [5, 6, 7, 5],
      generation_mw: [210, 240, 260, 220],
      timestep_hours: 1.0,
    }
    const result = await runDynamicLineRating('jwt-token', payload)

    expect(apiFetchMock).toHaveBeenCalledWith('/dso-deferral/dynamic-line-rating', {
      method: 'POST',
      token: 'jwt-token',
      body: JSON.stringify(payload),
    })
    expect(result).toBe(mockResponse)
  })

  it('posts power quality harmonics payloads with compensation fields', async () => {
    const mockResponse = {
      delta: { total_cost_savings_eur: 480.2, peak_tdd_reduction_pct: 6.4 },
    }
    apiFetchMock.mockResolvedValue(mockResponse)

    const payload = {
      p_kw: [700, 850, 950, 800],
      q_kvar: [420, 520, 600, 480],
      v_ll_kv: 10,
      s_sc_mva: 80,
      harmonic_spectrum_ratios: { 5: 0.14, 7: 0.09 },
      cap_step_kvar: 100,
      cap_num_steps: 4,
      statcom_max_kvar: 250,
      apf_max_current_a: 20,
    }
    const result = await runPowerQualityHarmonics('jwt-token', payload)

    expect(apiFetchMock).toHaveBeenCalledWith('/dso-deferral/power-quality-harmonics', {
      method: 'POST',
      token: 'jwt-token',
      body: JSON.stringify(payload),
    })
    expect(result).toBe(mockResponse)
  })

  it('propagates API errors cleanly', async () => {
    apiFetchMock.mockRejectedValue(new Error('Environment 999 not found'))

    await expect(
      runDynamicLineRating('jwt-token', {
        environment_id: 999,
        conductor: 'hawk_477_acsr',
        voltage_kv: 110,
        ambient_temp_c: [10, 10, 10, 10],
        wind_speed_m_per_s: [4, 4, 4, 4],
        generation_mw: [100, 100, 100, 100],
      }),
    ).rejects.toThrow('Environment 999 not found')
  })
})
