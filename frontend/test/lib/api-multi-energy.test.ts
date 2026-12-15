import { afterEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from '@/lib/api/core'
import {
  DHN_SAMPLE_PRESETS,
  SECTOR_SAMPLE_PRESETS,
  THERMAL_SAMPLE_PRESETS,
  evaluateDistrictHeating,
  evaluateSectorCoupling,
  evaluateThermalFlex,
} from '@/lib/api/multi-energy'

function makeOkResponse(body: unknown, status = 200): Response {
  return {
    ok: true,
    status,
    statusText: 'OK',
    json: () => Promise.resolve(body),
  } as unknown as Response
}

function makeErrorResponse(status: number, body: unknown): Response {
  return {
    ok: false,
    status,
    statusText: 'Error',
    json: () => Promise.resolve(body),
  } as unknown as Response
}

describe('multi-energy API client', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('calls POST /multi-energy/thermal-flex with auth header and payload', async () => {
    const mockRes = {
      data_source: 'sample_preset',
      is_sample: true,
      baseline_delta: { preheat_shift_kwh_th: 42.5, coasting_hours: 4.2 },
    }
    const mockFetch = vi.fn().mockResolvedValue(makeOkResponse(mockRes))
    vi.stubGlobal('fetch', mockFetch)

    const payload = THERMAL_SAMPLE_PRESETS[0].payload
    const result = await evaluateThermalFlex('tok-123', payload)

    expect(result).toEqual(mockRes)
    expect(mockFetch).toHaveBeenCalledTimes(1)
    const [url, init] = mockFetch.mock.calls[0] as [string, RequestInit]
    expect(url).toContain('/multi-energy/thermal-flex')
    expect(init.method).toBe('POST')
    expect((init.headers as Record<string, string>).Authorization).toBe('Bearer tok-123')
    expect(JSON.parse(String(init.body))).toEqual(payload)
  })

  it('calls POST /multi-energy/sector-coupling with auth header and payload', async () => {
    const mockRes = {
      data_source: 'environment_db',
      is_sample: false,
      baseline_delta: { peak_flex_up_kw: 110, energy_conserved: true },
    }
    const mockFetch = vi.fn().mockResolvedValue(makeOkResponse(mockRes))
    vi.stubGlobal('fetch', mockFetch)

    const payload = SECTOR_SAMPLE_PRESETS[0].payload
    const result = await evaluateSectorCoupling('tok-456', payload)

    expect(result).toEqual(mockRes)
    const [url, init] = mockFetch.mock.calls[0] as [string, RequestInit]
    expect(url).toContain('/multi-energy/sector-coupling')
    expect(init.method).toBe('POST')
    expect((init.headers as Record<string, string>).Authorization).toBe('Bearer tok-456')
  })

  it('calls POST /multi-energy/district-heating and propagates ApiError on 422', async () => {
    const mockFetch = vi
      .fn()
      .mockResolvedValueOnce(
        makeOkResponse({
          data_source: 'sample_preset',
          is_sample: true,
          baseline_delta: { heat_loss_reduction_pct: 68.4, network_generation: '5GDHC' },
        }),
      )
      .mockResolvedValueOnce(
        makeErrorResponse(422, { detail: 'Network must have exactly 1 source node' }),
      )
    vi.stubGlobal('fetch', mockFetch)

    const payload = DHN_SAMPLE_PRESETS[0].payload
    const okRes = await evaluateDistrictHeating('tok-789', payload)
    expect(okRes.baseline_delta.network_generation).toBe('5GDHC')
    const [url, init] = mockFetch.mock.calls[0] as [string, RequestInit]
    expect(url).toContain('/multi-energy/district-heating')
    expect(init.method).toBe('POST')

    await expect(evaluateDistrictHeating('tok-789', payload)).rejects.toBeInstanceOf(ApiError)
  })

  it('explicitly labels all sample presets as Sample', () => {
    for (const preset of [
      ...THERMAL_SAMPLE_PRESETS,
      ...SECTOR_SAMPLE_PRESETS,
      ...DHN_SAMPLE_PRESETS,
    ]) {
      expect(preset.label.toLowerCase()).toContain('sample')
      expect(preset.payload.preset_label?.toLowerCase()).toContain('sample')
    }
  })
})
