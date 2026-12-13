import { afterEach, describe, expect, it, vi } from 'vitest'

import {
  evaluatePortfolioScorecard,
  runStudyPipeline,
  verifyStudyReplay,
} from '@/lib/api/study-pipelines'

function makeJsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    statusText: status === 200 ? 'OK' : 'Error',
    headers: { 'Content-Type': 'application/json' },
  })
}

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('study-pipelines API client', () => {
  it('posts to /study-pipelines/run with bearer token and JSON body', async () => {
    const stubPayload = {
      pipeline_version: '1.0.0',
      is_sample: true,
      sample_label: 'Sample scenario (labelled): NL Commercial Office PV + BESS',
    }
    const mockFetch = vi.fn().mockResolvedValue(makeJsonResponse(stubPayload))
    vi.stubGlobal('fetch', mockFetch)

    const res = await runStudyPipeline('jwt-token-123', {
      sample_preset: 'nl_office_pv_bess',
      horizon_hours: 168,
      seed: 42,
    })

    expect(res).toEqual(stubPayload)
    expect(mockFetch).toHaveBeenCalledTimes(1)
    const [url, init] = mockFetch.mock.calls[0] as [string, RequestInit]
    expect(url).toContain('/study-pipelines/run')
    expect(init.method).toBe('POST')
    expect((init.headers as Record<string, string>).Authorization).toBe('Bearer jwt-token-123')
    expect(JSON.parse(String(init.body))).toEqual({
      sample_preset: 'nl_office_pv_bess',
      horizon_hours: 168,
      seed: 42,
    })
  })

  it('posts to /study-pipelines/scorecard with standalone scenarios', async () => {
    const stubScorecard = {
      scenario_count: 1,
      scenario_ids: ['opt_a'],
      portfolio_summary: { best_topsis_scenario_id: 'opt_a' },
    }
    const mockFetch = vi.fn().mockResolvedValue(makeJsonResponse(stubScorecard))
    vi.stubGlobal('fetch', mockFetch)

    const res = await evaluatePortfolioScorecard('jwt-token-456', {
      baseline: { electricity_markets: { energy_cost_eur: 50000 } },
      scenarios: [{ scenario_id: 'opt_a', pillars: { electricity_markets: { energy_cost_eur: 35000 } } }],
    })

    expect(res).toEqual(stubScorecard)
    const [url, init] = mockFetch.mock.calls[0] as [string, RequestInit]
    expect(url).toContain('/study-pipelines/scorecard')
    expect(init.method).toBe('POST')
    expect((init.headers as Record<string, string>).Authorization).toBe('Bearer jwt-token-456')
  })

  it('posts to /study-pipelines/replay-verify with study package', async () => {
    const stubVerify = {
      signature_valid: true,
      fingerprint_matches: true,
      results_identical: true,
      max_numeric_diff: 0,
      original_fingerprint_sha256: 'abc',
      recomputed_fingerprint_sha256: 'abc',
      checked_metrics: {},
      notes: ['Verified'],
    }
    const mockFetch = vi.fn().mockResolvedValue(makeJsonResponse(stubVerify))
    vi.stubGlobal('fetch', mockFetch)

    const res = await verifyStudyReplay('jwt-token-789', {
      study_package: { manifest: { study_fingerprint_sha256: 'abc' } },
    })

    expect(res).toEqual(stubVerify)
    const [url, init] = mockFetch.mock.calls[0] as [string, RequestInit]
    expect(url).toContain('/study-pipelines/replay-verify')
    expect(init.method).toBe('POST')
    expect((init.headers as Record<string, string>).Authorization).toBe('Bearer jwt-token-789')
  })
})
