import { beforeEach, describe, expect, it, vi } from 'vitest'

const apiFetchMock = vi.hoisted(() => vi.fn())

vi.mock('@/lib/api/core', () => ({
  apiFetch: apiFetchMock,
  apiFetchBlob: vi.fn(),
}))

import { simulateP2PAuction, simulateTariffFairness } from '@/lib/api/community-markets'
import {
  P2P_PRESETS,
  TARIFF_PRESETS,
} from '@/components/community-markets/community-markets-presets'

describe('community markets API client', () => {
  beforeEach(() => {
    apiFetchMock.mockReset()
  })

  it('posts P2P double auction payloads with kWh keys and Bearer token', async () => {
    apiFetchMock.mockResolvedValue({
      mechanism: 'uniform',
      total_p2p_traded_kwh: 42.5,
      community_bill_savings_eur: 10.2,
    })

    const preset = P2P_PRESETS[0]
    await simulateP2PAuction('jwt-token-123', {
      ...preset.payload,
      environment_id: 7,
    })

    expect(apiFetchMock).toHaveBeenCalledTimes(1)
    const [path, options] = apiFetchMock.mock.calls[0] as [string, RequestInit & { token?: string }]
    expect(path).toBe('/community-markets/p2p-auction')
    expect(options.method).toBe('POST')
    expect(options.token).toBe('jwt-token-123')

    const parsedBody = JSON.parse(String(options.body))
    expect(parsedBody.environment_id).toBe(7)
    expect(parsedBody.agents[0]).toHaveProperty('load_kwh')
    expect(parsedBody.agents[0]).toHaveProperty('generation_kwh')
    expect(parsedBody.retail_price_eur_per_kwh).toBeGreaterThanOrEqual(
      parsedBody.feed_in_tariff_eur_per_kwh,
    )
  })

  it('posts tariff fairness payloads with kW and pv_generation_kw keys', async () => {
    apiFetchMock.mockResolvedValue({
      all_revenue_adequate: true,
      scorecard: [],
    })

    const preset = TARIFF_PRESETS[0]
    await simulateTariffFairness('jwt-token-456', {
      ...preset.payload,
      environment_id: 9,
    })

    expect(apiFetchMock).toHaveBeenCalledTimes(1)
    const [path, options] = apiFetchMock.mock.calls[0] as [string, RequestInit & { token?: string }]
    expect(path).toBe('/community-markets/tariff-fairness')
    expect(options.method).toBe('POST')
    expect(options.token).toBe('jwt-token-456')

    const parsedBody = JSON.parse(String(options.body))
    expect(parsedBody.environment_id).toBe(9)
    expect(parsedBody.customers[0]).toHaveProperty('load_kw')
    expect(parsedBody.customers[0]).toHaveProperty('pv_generation_kw')
    expect(parsedBody.customers[0]).not.toHaveProperty('generation_kw')
    expect(parsedBody.customers.length).toBeLessThanOrEqual(12)
  })

  it('labels all sample presets explicitly and enforces cooperative N <= 12 bound', () => {
    for (const preset of P2P_PRESETS) {
      expect(preset.badgeLabel).toBe('Sample scenario (labelled)')
      expect(preset.payload.agents.length).toBeGreaterThanOrEqual(2)
    }
    for (const preset of TARIFF_PRESETS) {
      expect(preset.badgeLabel).toBe('Sample scenario (labelled)')
      expect(preset.payload.customers.length).toBeGreaterThanOrEqual(2)
      expect(preset.payload.customers.length).toBeLessThanOrEqual(12)
    }
  })
})
