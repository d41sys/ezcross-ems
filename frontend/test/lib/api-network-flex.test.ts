import { beforeEach, describe, expect, it, vi } from 'vitest'

const apiFetchMock = vi.hoisted(() => vi.fn())

vi.mock('@/lib/api/core', () => ({
  apiFetch: apiFetchMock,
  apiFetchBlob: vi.fn(),
}))

import {
  computePqFeasibleOperatingRegion,
  createSampleDutchLvAdmmRequest,
  createSampleDutchLvPqForRequest,
  solveNetworkAwareAdmm,
} from '@/lib/api/network-flex'

describe('network-flex API client', () => {
  beforeEach(() => {
    apiFetchMock.mockReset()
  })

  it('posts P-Q FOR requests via apiFetch with bearer token and sample preset metadata', async () => {
    const mockResponse = {
      data_source: 'sample_preset',
      environment_id: null,
      hydrated_pcc_s_max_kva: 75,
      hydration_notes: ['Using explicitly provided radial feeder parameters'],
      n_directions: 36,
      copper_plate_for: {
        vertices: [
          { p_kw: 40, q_kvar: 0 },
          { p_kw: 0, q_kvar: 40 },
          { p_kw: -40, q_kvar: 0 },
          { p_kw: 0, q_kvar: -40 },
        ],
        vertex_count: 4,
        area_kva2: 3200,
        p_min_kw: -40,
        p_max_kw: 40,
        q_min_kvar: -40,
        q_max_kvar: 40,
        all_vertices_feasible: true,
        binding_buses: [],
        binding_branches: [],
      },
      network_aware_for: {
        vertices: [
          { p_kw: 30, q_kvar: 0 },
          { p_kw: 0, q_kvar: 30 },
          { p_kw: -25, q_kvar: 0 },
          { p_kw: 0, q_kvar: -30 },
        ],
        vertex_count: 4,
        area_kva2: 1650,
        p_min_kw: -25,
        p_max_kw: 30,
        q_min_kvar: -30,
        q_max_kvar: 30,
        all_vertices_feasible: true,
        binding_buses: [
          {
            bus_id: 'B3_END',
            binding_directions: 12,
            min_voltage_pu: 0.9,
            max_voltage_pu: 1.1,
            bound_hit: 'both',
          },
        ],
        binding_branches: [
          {
            branch_id: 'L3_B2_B3',
            binding_directions: 8,
            max_loading_pct: 98.1,
          },
        ],
      },
      baseline_delta: {
        copper_plate_area_kva2: 3200,
        network_aware_area_kva2: 1650,
        for_area_shrink_pct: 48.4375,
        active_import_headroom_delta_kw: -10,
        active_export_headroom_delta_kw: -15,
        reactive_inductive_delta_kvar: -10,
        reactive_capacitive_delta_kvar: -10,
        binding_buses: [],
        binding_branches: [],
      },
    }
    apiFetchMock.mockResolvedValue(mockResponse)

    const payload = createSampleDutchLvPqForRequest({ nDirections: 36 })
    const result = await computePqFeasibleOperatingRegion('jwt-token', payload)

    expect(apiFetchMock).toHaveBeenCalledTimes(1)
    expect(apiFetchMock).toHaveBeenCalledWith(
      '/network-flex/pq-for',
      expect.objectContaining({
        method: 'POST',
        token: 'jwt-token',
      }),
    )
    expect(payload.preset_source).toBe('sample_preset')
    expect(payload.feeder.v_nom_kv).toBe(0.4)
    expect(payload.feeder.buses.filter((b) => b.is_slack)).toHaveLength(1)
    expect(result.baseline_delta.for_area_shrink_pct).toBeCloseTo(48.4375)
  })

  it('posts LinDistFlow ADMM requests with environment hydration when environmentId is passed', async () => {
    const mockResponse = {
      data_source: 'database_environment_with_user_feeder',
      environment_id: 42,
      hydrated_pcc_s_max_kva: 80,
      hydration_notes: ['Hydrated PCC transformer rating (80.0 kVA)'],
      converged: true,
      iterations: 44,
      final_rho: 0.2,
      primal_residual_history: [1.0, 0.001],
      dual_residual_history: [0.5, 0.0005],
      rho_history: [0.1, 0.2],
      network_aware: {
        total_cost_eur: 9.1,
        bus_voltages_pu: { B0_PCC: [1.0], B3_END: [1.09] },
        v_min_pu: 0.99,
        v_max_pu: 1.09,
        voltage_violations: 0,
        max_voltage_excursion_pu: 0,
        branch_loading_pct: { L1_PCC_B1: [50] },
        branch_peak_loading_pct: { L1_PCC_B1: 50 },
        max_branch_loading_pct: 50,
        thermal_violations: 0,
        pcc_p_kw: [10],
        pcc_q_kvar: [0],
        pcc_loading_pct: [12.5],
        max_pcc_loading_pct: 12.5,
        pcc_violations: 0,
        bus_congestion_shadow_price_eur_per_kwh: { B3_END: [0.02] },
        branch_congestion_shadow_price_eur_per_kvah: { L1_PCC_B1: [0.0] },
        max_congestion_shadow_price_eur_per_kwh: 0.02,
        all_inverters_feasible: true,
        building_exchanges: {},
      },
      copper_plate_baseline: {
        total_cost_eur: 8.9,
        bus_voltages_pu: { B0_PCC: [1.0], B3_END: [1.14] },
        v_min_pu: 0.99,
        v_max_pu: 1.14,
        voltage_violations: 6,
        max_voltage_excursion_pu: 0.04,
        branch_loading_pct: { L1_PCC_B1: [110] },
        branch_peak_loading_pct: { L1_PCC_B1: 110 },
        max_branch_loading_pct: 110,
        thermal_violations: 2,
        pcc_p_kw: [10],
        pcc_q_kvar: [0],
        pcc_loading_pct: [12.5],
        max_pcc_loading_pct: 12.5,
        pcc_violations: 0,
      },
      centralized_reference: {
        total_cost_eur: 9.1,
        admm_vs_centralized_rel_gap: 1e-6,
        v_min_pu: 0.99,
        v_max_pu: 1.09,
        voltage_violations: 0,
        thermal_violations: 0,
      },
      baseline_delta: {
        voltage_violations_eliminated: 6,
        thermal_violations_eliminated: 2,
        max_voltage_excursion_reduction_pu: 0.04,
        network_feasibility_cost_delta_eur: 0.2,
      },
      privacy_audit: {
        shared_fields: ['p_net_kw', 'q_net_kvar'],
        private_fields_retained_locally: ['demand_kw', 'pv_kw', 'bess_soc', 'curtailment_kw'],
        coordinator_accesses_private_profiles: false,
      },
    }
    apiFetchMock.mockResolvedValue(mockResponse)

    const payload = createSampleDutchLvAdmmRequest({
      environmentId: 42,
      pccSmaxKva: null,
      maxIter: 300,
    })
    const result = await solveNetworkAwareAdmm('jwt-token', payload)

    expect(apiFetchMock).toHaveBeenCalledTimes(1)
    expect(apiFetchMock).toHaveBeenCalledWith(
      '/network-flex/admm-opf',
      expect.objectContaining({
        method: 'POST',
        token: 'jwt-token',
      }),
    )
    expect(payload.environment_id).toBe(42)
    expect(payload.feeder.pcc_s_max_kva).toBeNull()
    expect(payload.buildings).toHaveLength(3)
    expect(result.baseline_delta.voltage_violations_eliminated).toBe(6)
    expect(result.privacy_audit.coordinator_accesses_private_profiles).toBe(false)
  })
})
