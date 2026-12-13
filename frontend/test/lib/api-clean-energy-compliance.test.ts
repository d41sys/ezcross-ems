import { afterEach, describe, expect, it, vi } from 'vitest'

import { ApiError } from '@/lib/api/core'
import {
  evaluateEpbdSri,
  evaluateHourlyGoo,
  evaluatePpaHedge,
  getSriCatalogue,
  type EpbdSriResponse,
  type HourlyGooResponse,
  type PpaHedgeResponse,
  type SriCatalogueResponse,
} from '@/lib/api/clean-energy-compliance'

function makeJsonResponse(body: unknown, status = 200, statusText = 'OK'): Response {
  return new Response(JSON.stringify(body), {
    status,
    statusText,
    headers: { 'Content-Type': 'application/json' },
  })
}

function stubFetchWith(response: Response): ReturnType<typeof vi.fn> {
  const mockFetch = vi.fn().mockResolvedValue(response)
  vi.stubGlobal('fetch', mockFetch)
  return mockFetch
}

describe('clean-energy-compliance API client', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('getSriCatalogue calls GET /clean-energy-compliance/sri-catalogue with method query and Bearer token', async () => {
    const mockBody: SriCatalogueResponse = {
      method: 'B',
      service_count: 54,
      domains: ['heating', 'monitoring_control'],
      impact_criteria: ['energy_efficiency'],
      services: {},
    }
    const mockFetch = stubFetchWith(makeJsonResponse(mockBody))

    const result = await getSriCatalogue('jwt-token-123', 'B')
    expect(result).toEqual(mockBody)

    const [url, init] = mockFetch.mock.calls[0] as [string, RequestInit]
    expect(url).toContain('/api/v1/clean-energy-compliance/sri-catalogue?method=B')
    expect((init.headers as Record<string, string>).Authorization).toBe('Bearer jwt-token-123')
  })

  it('evaluateEpbdSri posts preset and budget override to /clean-energy-compliance/epbd-sri', async () => {
    const mockBody: EpbdSriResponse = {
      preset_used: 'nl_campus',
      is_sample: true,
      hydration: null,
      sri: {
        method: 'A',
        country: 'NL',
        climate_zone: 'western_europe',
        building_type: 'non_residential',
        sri_pct: 42.5,
        sri_class: 'E',
        pillar_scores_pct: {},
        impact_scores_pct: {},
        domain_scores_pct: {},
        applicable_service_count: 27,
        total_catalogue_service_count: 27,
      },
      epbd_compliance: null,
      retrofit_optimization: null,
      summary: {
        sri_pct: 42.5,
        sri_class: 'E',
        epbd_overall_compliant: false,
        recommended_retrofit_ids: ['bacs_core'],
        post_retrofit_sri_pct: 64.0,
        post_retrofit_sri_class: 'D',
      },
    }
    const mockFetch = stubFetchWith(makeJsonResponse(mockBody))

    const res = await evaluateEpbdSri('tok-epbd', {
      preset: 'nl_campus',
      environment_id: 12,
      budget_eur_override: 85000,
    })
    expect(res.summary.post_retrofit_sri_pct).toBe(64.0)

    const [url, init] = mockFetch.mock.calls[0] as [string, RequestInit]
    expect(url).toContain('/api/v1/clean-energy-compliance/epbd-sri')
    expect(init.method).toBe('POST')
    expect(JSON.parse(String(init.body))).toEqual({
      preset: 'nl_campus',
      environment_id: 12,
      budget_eur_override: 85000,
    })
    expect((init.headers as Record<string, string>).Authorization).toBe('Bearer tok-epbd')
  })

  it('evaluateHourlyGoo posts 24/7 CFE options to /clean-energy-compliance/hourly-goo', async () => {
    const mockBody: HourlyGooResponse = {
      preset_used: 'se_nordic_247',
      is_sample: true,
      hydration: null,
      horizon_steps: 72,
      dt_hours: 1,
      portfolio: {
        total_load_mwh: 120,
        total_renewable_generation_mwh: 140,
        total_eligible_renewable_mwh: 140,
        total_ineligible_mwh: 0,
        ppa_fixed_cost_eur: 6000,
        load_zones: ['SE3'],
        sites: [],
        assets: [],
      },
      accounting: {
        raw_hourly_cfe_score: 0.78,
        baseline_hourly_cfe_score: 0.78,
        optimized_hourly_cfe_score: 0.91,
        cfe_uplift_pp: 13.0,
        monthly_matching_score: 0.98,
        annual_volumetric_score: 1.0,
        annual_renewable_to_load_ratio: 1.16,
        baseline_hourly_matched_mwh: 93.6,
        optimized_hourly_matched_mwh: 109.2,
        monthly_matched_mwh: 117.6,
        annual_matched_mwh: 120,
        baseline_unmatched_residual_mwh: 26.4,
        optimized_unmatched_residual_mwh: 10.8,
        baseline_residual_emissions_tco2: 1.19,
        optimized_residual_emissions_tco2: 0.49,
        avoided_emissions_tco2: 0.7,
        hourly_vs_monthly_greenwashing_gap_pp: 20.0,
        post_storage_hourly_vs_monthly_gap_pp: 7.0,
        hourly_vs_annual_greenwashing_gap_pp: 22.0,
        post_storage_hourly_vs_annual_gap_pp: 9.0,
        unmatched_volume_hidden_by_monthly_mwh: 24.0,
      },
      economics: {
        baseline_cost_eur: 5000,
        optimized_cost_eur: 4100,
        cost_savings_eur: 900,
        ppa_fixed_cost_eur: 6000,
        storage_annualized_capex_eur: 9500,
        baseline_total_portfolio_cost_eur: 11000,
        optimized_total_portfolio_cost_eur: 19600,
        net_abatement_cost_eur: 8600,
        effective_mac_eur_per_tco2: 12285.7,
        baseline_breakdown: {},
        optimized_breakdown: {},
      },
      storage_dispatch: {
        enabled: true,
        bidding_zone: 'SE3',
        renewable_only_charging: true,
        total_charged_mwh: 18,
        total_discharged_mwh: 16.2,
        renewable_charged_mwh: 18,
        grid_charged_mwh: 0,
        initial_soc_mwh: 1.8,
        terminal_soc_mwh: 1.8,
      },
      compliance: {
        target_cfe_score: 0.9,
        baseline_meets_cfe_target: false,
        optimized_meets_cfe_target: true,
        cfe_gap_to_target_baseline_pp: 12.0,
        cfe_gap_to_target_optimized_pp: 0.0,
        rfnbo_temporal_mode: 'hourly',
        rfnbo_target_score: 0.9,
        rfnbo_temporal_score_optimized: 0.91,
        require_additionality: true,
        require_bidding_zone_match: true,
        all_contracted_assets_additional: true,
        all_contracted_assets_zone_matched: true,
        rfnbo_compliant: true,
        rfnbo_non_compliance_reasons: [],
      },
      timeseries: null,
    }
    const mockFetch = stubFetchWith(makeJsonResponse(mockBody))

    const res = await evaluateHourlyGoo('tok-goo', {
      preset: 'se_nordic_247',
      horizon_hours: 72,
      disable_storage: false,
    })
    expect(res.accounting.cfe_uplift_pp).toBe(13.0)

    const [url, init] = mockFetch.mock.calls[0] as [string, RequestInit]
    expect(url).toContain('/api/v1/clean-energy-compliance/hourly-goo')
    expect(init.method).toBe('POST')
  })

  it('evaluatePpaHedge posts hedge payload and surfaces ApiError on 422', async () => {
    const mockBody: PpaHedgeResponse = {
      preset_used: 'two_way_cfd_collar',
      is_sample: true,
      hydration: null,
      n_steps: 168,
      dt_hours: 1,
      bucket_steps: 24,
      n_buckets: 7,
      has_partial_final_bucket: false,
      confidence_level: 0.95,
      total_merchant_revenue_eur: 45000,
      total_hedged_revenue_eur: 48200,
      total_hedge_settlement_eur: 3200,
      merchant_mean_bucket_eur: 6428,
      hedged_mean_bucket_eur: 6885,
      merchant_std_bucket_eur: 2500,
      hedged_std_bucket_eur: 950,
      merchant_variance_bucket_eur2: 6250000,
      hedged_variance_bucket_eur2: 902500,
      variance_reduction_pct: 85.56,
      merchant_var95_eur: 2100,
      hedged_var95_eur: 5100,
      var95_uplift_eur: 3000,
      merchant_cvar95_eur: 1800,
      hedged_cvar95_eur: 4900,
      cvar95_uplift_eur: 3100,
      cashflow_reconciled: true,
      merchant_bucket_cashflows_eur: [6000, 7000],
      hedged_bucket_cashflows_eur: [6800, 6900],
      settlement_summary: null,
      capture_metrics: {
        n_steps: 168,
        dt_hours: 1,
        total_generation_mwh: 700,
        merchant_revenue_eur: 45000,
        baseload_price_eur_per_mwh: 74,
        capture_price_eur_per_mwh: 64.3,
        capture_rate: 0.87,
        cannibalization_discount_eur_per_mwh: 9.7,
        profile_risk_cost_eur: 6800,
        negative_price_threshold_eur_per_mwh: 0,
        negative_price_steps: 6,
        negative_price_hours: 6,
        negative_price_generation_mwh: 32,
        negative_price_generation_share: 0.045,
        max_negative_streak_steps: 6,
        max_negative_streak_hours: 6,
        negative_streak_count: 1,
        suspended_step_count: 6,
        suspended_generation_mwh: 32,
      },
    }
    stubFetchWith(makeJsonResponse(mockBody))

    const ok = await evaluatePpaHedge('tok-ppa', { preset: 'two_way_cfd_collar' })
    expect(ok.cashflow_reconciled).toBe(true)
    expect(ok.variance_reduction_pct).toBeCloseTo(85.56)

    stubFetchWith(
      makeJsonResponse(
        { detail: "contracts[0]: 'curtail_on_negative' is not supported in multi-contract overlays" },
        422,
        'Unprocessable Entity',
      ),
    )

    await expect(
      evaluatePpaHedge('tok-ppa', { preset: 'pap_ppa' }),
    ).rejects.toThrowError(ApiError)
  })
})
