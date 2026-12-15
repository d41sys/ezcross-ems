import { afterEach, describe, expect, it, vi } from 'vitest'

import {
  ApiError,
  evaluateDistrictLecEnergySharing,
  evaluateDistrictMicrogridResilience,
  evaluateDistrictProjectFinance,
} from '@/lib/api'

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

describe('district-planning API client', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('POSTs project-finance payload with bearer token and returns response', async () => {
    const sampleResponse = {
      data_source: 'sample_preset',
      environment_id: null,
      environment_context: null,
      hydration_notes: [],
      revenue_streams: {
        energy_savings_eur: 54000,
        faas_revenue_eur: 22000,
        annual_revenue_eur: 76000,
        streams_separated: true,
      },
      baseline_delta: {
        baseline_label: 'no_faas_energy_savings_only',
        baseline_npv_eur: 10000,
        baseline_simple_payback_years: 12.0,
        baseline_discounted_payback_years: 14.2,
        baseline_irr: 0.065,
        npv_delta_eur: 185000,
        payback_delta_years: -4.2,
        payback_delta_pct: -35.0,
        o1_payback_target_met: true,
        irr_delta: 0.055,
      },
      inputs: {},
      cashflows_eur: [-480000, 62000],
      operating_cashflows_eur: [62000],
      annual_revenues_eur: [76000],
      annual_opex_series_eur: [14000],
      valuation: {
        npv_eur: 195000,
        irr: 0.12,
        mirr: 0.095,
        simple_payback_years: 7.8,
        discounted_payback_years: 9.5,
        profitability_index: 1.4,
        benefit_cost_ratio: 1.4,
        pv_inflows_eur: 675000,
        pv_outflows_eur: 480000,
        cumulative_cashflows_eur: [-480000, -418000],
        cumulative_discounted_cashflows_eur: [-480000, -421500],
        npv_reconciled: true,
      },
      debt: null,
      lcoe_and_sensitivity: {
        lcoe_eur_per_mwh: 88.4,
        lcoe_eur_per_kwh: 0.0884,
        pv_total_cost_eur: 600000,
        pv_opex_eur: 120000,
        pv_residual_eur: 0,
        pv_energy_mwh: 6780,
        total_undiscounted_energy_mwh: 7800,
        base_npv_eur: 195000,
        swing_pct: 20,
        tornado: [],
      },
      reconciliation: {
        cashflow_sum_eur: 100000,
        expected_net_cashflow_eur: 100000,
        cashflow_reconciled: true,
        npv_pv_identity_reconciled: true,
        npv_valuation_vs_sensitivity_reconciled: true,
        irr_residual_eur: 1e-12,
        irr_reconciled: true,
        debt_principal_reconciled: true,
        all_checks_passed: true,
      },
    }

    const mockFetch = stubFetchWith(makeJsonResponse(sampleResponse))
    const result = await evaluateDistrictProjectFinance('test-jwt', {
      capex_eur: 480000,
      annual_opex_eur: 14000,
      lifetime_years: 15,
      discount_rate: 0.06,
      energy_savings_eur: 54000,
      faas_revenue_eur: 22000,
      is_sample_preset: true,
    })

    expect(result.baseline_delta.o1_payback_target_met).toBe(true)
    expect(result.revenue_streams.streams_separated).toBe(true)
    const [url, init] = mockFetch.mock.calls[0] as [string, RequestInit]
    expect(url).toContain('/district-planning/project-finance')
    expect(init.method).toBe('POST')
    expect((init.headers as Record<string, string>).Authorization).toBe('Bearer test-jwt')
  })

  it('POSTs microgrid-resilience payload and handles 404 errors via ApiError', async () => {
    const mockFetch = stubFetchWith(
      makeJsonResponse({ detail: 'Environment 999 not found' }, 404, 'Not Found'),
    )

    await expect(
      evaluateDistrictMicrogridResilience('test-jwt', {
        environment_id: 999,
        outage: { critical_load_kw: [25, 30] },
      }),
    ).rejects.toMatchObject({
      name: 'ApiError',
      status: 404,
      message: 'Environment 999 not found',
    })

    const [url, init] = mockFetch.mock.calls[0] as [string, RequestInit]
    expect(url).toContain('/district-planning/microgrid-resilience')
    expect(init.method).toBe('POST')
  })

  it('POSTs lec-energy-sharing payload and returns settlement + conservation receipt', async () => {
    const lecResponse = {
      data_source: 'user_supplied',
      environment_id: null,
      environment_context: null,
      hydration_notes: [],
      key_type: 'dynamic_proportional',
      horizon_steps: 2,
      baseline_delta: {
        baseline_label: 'standalone_individual_billing',
        standalone_total_bill_eur: 12.5,
        community_total_bill_eur: 9.2,
        community_savings_eur: 3.3,
        community_savings_pct: 26.4,
        grid_import_reduction_kwh: 15.0,
        self_consumption_gain_kwh: 15.0,
        individually_rational: true,
      },
      allocation: {
        key_type: 'dynamic_proportional',
        horizon_steps: 2,
        community: {
          total_pool_kwh_sum: 20,
          total_net_demand_kwh_sum: 35,
          total_allocated_kwh_sum: 15,
          total_grid_export_kwh_sum: 5,
          total_grid_import_kwh_sum: 20,
          self_sufficiency_ratio: 0.43,
          pool_utilization_ratio: 0.75,
        },
        energy_balance: { conserved: true },
      },
      settlement: {
        key_type: 'dynamic_proportional',
        horizon_steps: 2,
        members: [],
        total_standalone_bill_eur: 12.5,
        total_community_bill_eur: 9.2,
        sum_member_savings_eur: 3.3,
        total_community_savings_eur: 3.3,
        total_community_asset_dividend_eur: 0,
        individually_rational: true,
        reconciliation: {
          conserved: true,
          savings_conserved: true,
          bill_delta_conserved: true,
          member_bill_diff_consistent: true,
          savings_residual_eur: 0,
        },
      },
      shapley: null,
      fairness: {
        member_count: 2,
        total_savings_eur: 3.3,
        jain_index_savings: 0.96,
        gini_savings: 0.08,
        jain_index_savings_per_kwh: 0.99,
        gini_savings_per_kwh: 0.03,
      },
      shapley_comparison: null,
      conservation_receipt: {
        energy_conserved: true,
        financial_conserved: true,
        individually_rational: true,
        shapley_efficiency_satisfied: null,
        shapley_individually_rational: null,
        shapley_core_stable: null,
        all_conservation_checks_passed: true,
      },
    }

    const mockFetch = stubFetchWith(makeJsonResponse(lecResponse))
    const res = await evaluateDistrictLecEnergySharing('test-jwt', {
      members: [
        { member_id: 'm1', demand_kwh: [5, 6], generation_kwh: [10, 0] },
        { member_id: 'm2', demand_kwh: [8, 4], generation_kwh: [0, 0] },
      ],
      key_type: 'dynamic_proportional',
      retail_import_eur_per_kwh: 0.3,
      feed_in_eur_per_kwh: 0.08,
      include_shapley: false,
    })

    expect(res.conservation_receipt.all_conservation_checks_passed).toBe(true)
    expect(res.baseline_delta.community_savings_eur).toBe(3.3)
    const [url, init] = mockFetch.mock.calls[0] as [string, RequestInit]
    expect(url).toContain('/district-planning/lec-energy-sharing')
    expect(init.method).toBe('POST')
    expect(ApiError).toBeDefined()
  })
})
