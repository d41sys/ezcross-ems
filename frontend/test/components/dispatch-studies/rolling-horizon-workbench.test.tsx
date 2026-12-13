import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const {
  useSessionMock,
  getEnvironmentsMock,
  runRollingHorizonStudyMock,
  runIntradayRedispatchStudyMock,
  buildStudyManifestMock,
} = vi.hoisted(() => ({
  useSessionMock: vi.fn(),
  getEnvironmentsMock: vi.fn(),
  runRollingHorizonStudyMock: vi.fn(),
  runIntradayRedispatchStudyMock: vi.fn(),
  buildStudyManifestMock: vi.fn(),
}))

vi.mock('next-auth/react', () => ({
  useSession: () => useSessionMock(),
}))

vi.mock('@/components/charts/echarts-base', () => ({
  EChartsBase: () => <div data-testid="mock-echarts" />,
}))

vi.mock('@/lib/api', async (importOriginal) => {
  const actual = await importOriginal<Record<string, unknown>>()
  return {
    ...actual,
    getEnvironments: (...args: unknown[]) => getEnvironmentsMock(...args),
    runRollingHorizonStudy: (...args: unknown[]) => runRollingHorizonStudyMock(...args),
    runIntradayRedispatchStudy: (...args: unknown[]) => runIntradayRedispatchStudyMock(...args),
    buildStudyManifest: (...args: unknown[]) => buildStudyManifestMock(...args),
  }
})

import { RollingHorizonWorkbench } from '@/components/dispatch-studies/rolling-horizon-workbench'
import type { RollingHorizonStudyResponse, StudyManifestResponse } from '@/lib/api'

const SAMPLE_ALGORITHM_PARAMS = {
  lookahead_steps: 4,
  bess: {
    capacity_kwh: 160,
    max_charge_kw: 50,
    max_discharge_kw: 50,
    min_soc: 0.1,
    max_soc: 0.9,
    initial_soc: 0.5,
    charge_efficiency: 0.95,
    discharge_efficiency: 0.95,
  },
  grid_import_limit_kw: 55,
  grid_export_limit_kw: 0,
  co2_kg_per_kwh: 0.25,
}

const SAMPLE_MANIFEST: StudyManifestResponse = {
  manifest_version: '1.0.0',
  site_hash: '1'.repeat(64),
  dataset_version: 'sample-preset-v1',
  dataset_hash: '2'.repeat(64),
  algorithm_id: 'rolling_horizon_dispatch_v1',
  algorithm_params_hash: '3'.repeat(64),
  baseline_id: 'uncontrolled_baseline',
  seed: 42,
  horizon_steps: 24,
  timestep_minutes: 60,
  study_fingerprint_sha256: 'a'.repeat(64),
}

const SAMPLE_ROLLING_RESPONSE: RollingHorizonStudyResponse = {
  data_source: 'sample_preset',
  baseline_label: 'uncontrolled_baseline',
  environment_id: null,
  simulation_id: null,
  hydration_notes: [],
  horizon_steps: 2,
  timestep_minutes: 60,
  lookahead_steps: 4,
  series: {
    net_grid_kw: [10, 12],
    bess_power_kw: [2, -1],
    soc: [0.5, 0.52],
    pv_curtailment_kw: [0, 0],
    deviation_kw: [0, 0.5],
    baseline_net_grid_kw: [12, 14],
    baseline_deviation_kw: [2, 2.5],
  },
  summary: {
    total_load_kwh: 40,
    total_pv_available_kwh: 20,
    total_pv_curtailed_kwh: 0,
    total_grid_import_kwh: 22,
    total_grid_export_kwh: 0,
    baseline_grid_import_kwh: 26,
    baseline_grid_export_kwh: 0,
    total_bess_charge_kwh: 4,
    total_bess_discharge_kwh: 4,
    initial_bess_energy_kwh: 80,
    final_bess_energy_kwh: 80,
    bess_energy_balance_error_kwh: 0,
    total_deviation_kwh: 0.5,
    baseline_total_deviation_kwh: 4.5,
    deviation_reduction_pct: 88.9,
    imbalance_cost_eur: 0.2,
    baseline_imbalance_cost_eur: 1.8,
    imbalance_cost_delta_eur: -1.6,
    retail_import_cost_eur: 5.5,
    baseline_retail_import_cost_eur: 6.5,
    avoided_cost_eur: 4.5,
    baseline_avoided_cost_eur: 3.5,
    market_revenue_eur: 0,
    self_consumption_pct: 100,
    baseline_self_consumption_pct: 90,
    self_sufficiency_pct: 45,
    baseline_self_sufficiency_pct: 35,
    peak_import_kw: 12,
    baseline_peak_import_kw: 14,
    co2_kg: 5.5,
    baseline_co2_kg: 6.5,
    zero_export_violations: 0,
    import_limit_violations: 0,
    soc_violations: 0,
  },
  scorecard: {
    objectives: {},
    revenue_streams: {
      market_revenue_eur: { candidate: 0, baseline: 0, delta_abs: 0, delta_pct: null },
      avoided_cost_eur: { candidate: 4.5, baseline: 3.5, delta_abs: 1.0, delta_pct: 28.57 },
      streams_separated: true,
    },
    metrics: {},
    targets_met_count: 2,
    targets_evaluated_count: 3,
    all_evaluated_targets_met: false,
  },
  algorithm_params: SAMPLE_ALGORITHM_PARAMS,
  manifest: SAMPLE_MANIFEST,
}

describe('RollingHorizonWorkbench', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    useSessionMock.mockReturnValue({
      data: {
        user: {
          id: '1',
          email: 'demo@digires.eu',
          name: 'Demo User',
          accessToken: 'real-nextauth-user-token',
          role: 'PROSUMER',
        },
      },
      status: 'authenticated',
    })
    getEnvironmentsMock.mockResolvedValue([
      {
        id: 7,
        name: 'Demo District',
        description: null,
        environment_type: 'LEC',
        status: 'PUBLISHED',
        country: 'NL',
        latitude: 51.44,
        longitude: 5.49,
        metadata: null,
        created_at: '2026-01-01T00:00:00Z',
        updated_at: '2026-01-01T00:00:00Z',
      },
    ])
    runRollingHorizonStudyMock.mockResolvedValue(SAMPLE_ROLLING_RESPONSE)
  })

  afterEach(() => {
    vi.clearAllMocks()
  })

  it('uses session.user.accessToken to hydrate environments and verify strict SHA-256 manifest match', async () => {
    const user = userEvent.setup()
    buildStudyManifestMock.mockResolvedValue(SAMPLE_MANIFEST)

    render(<RollingHorizonWorkbench />)

    await waitFor(() => {
      expect(getEnvironmentsMock).toHaveBeenCalledWith('real-nextauth-user-token')
    })

    await user.click(screen.getByRole('button', { name: 'Sample scenario (explicitly labelled)' }))

    await waitFor(() => {
      expect(runRollingHorizonStudyMock).toHaveBeenCalledWith(
        'real-nextauth-user-token',
        expect.objectContaining({ is_sample_preset: true }),
      )
    })

    await user.click(screen.getByRole('tab', { name: 'Study Manifest (SHA-256)' }))
    await user.click(screen.getByRole('button', { name: 'Verify deterministic re-hash' }))

    await waitFor(() => {
      expect(buildStudyManifestMock).toHaveBeenCalledWith(
        'real-nextauth-user-token',
        expect.objectContaining({
          site_hash: SAMPLE_MANIFEST.site_hash,
          dataset_hash: SAMPLE_MANIFEST.dataset_hash,
          algorithm_params: SAMPLE_ALGORITHM_PARAMS,
        }),
      )
    })

    expect(
      await screen.findByText('Deterministic SHA-256 verification passed'),
    ).toBeInTheDocument()
  })

  it('shows explicit error alert when re-hashed SHA-256 fingerprint or algorithm_params_hash mismatches', async () => {
    const user = userEvent.setup()
    buildStudyManifestMock.mockResolvedValue({
      ...SAMPLE_MANIFEST,
      algorithm_params_hash: '9'.repeat(64),
      study_fingerprint_sha256: 'f'.repeat(64),
    })

    render(<RollingHorizonWorkbench />)

    await user.click(screen.getByRole('button', { name: 'Sample scenario (explicitly labelled)' }))
    await waitFor(() => {
      expect(runRollingHorizonStudyMock).toHaveBeenCalledTimes(1)
    })

    await user.click(screen.getByRole('tab', { name: 'Study Manifest (SHA-256)' }))
    await user.click(screen.getByRole('button', { name: 'Verify deterministic re-hash' }))

    expect(
      await screen.findByText('Manifest hash verification mismatch'),
    ).toBeInTheDocument()
    expect(
      await screen.findByText(/Manifest SHA-256 verification mismatch: expected/i),
    ).toBeInTheDocument()
  })
})
