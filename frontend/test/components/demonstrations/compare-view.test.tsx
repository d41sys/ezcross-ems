import { beforeEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'

import { CompareView } from '@/components/demonstrations/screens/CompareView'
import { useExperimentsV2 } from '@/components/demonstrations/store'
import type { DemoRun } from '@/components/demonstrations/shared/useDemoData'
import type { Experiment } from '@/lib/api/experiments'

const mockGetExperiment = vi.fn()
const mockUseDemoRuns = vi.fn()

vi.mock('next/navigation', () => ({
  useSearchParams: () => new URLSearchParams(),
}))

vi.mock('@/lib/api/experiments', async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  getExperiment: (...args: unknown[]) => mockGetExperiment(...args),
}))

vi.mock('@/components/demonstrations/shared/useDemoData', () => ({
  useDemoRuns: (...args: unknown[]) => mockUseDemoRuns(...args),
}))

vi.mock('@/components/demonstrations/charts', () => ({
  LiveOverlayChart: () => <div data-testid="live-overlay-chart" />,
}))

function makeExperiment(id: number, name: string, metrics: Record<string, number>): Experiment {
  return {
    id,
    name,
    environmentId: 11,
    environmentName: 'TU/e Lab',
    engineId: 'milp',
    engineName: 'MILP',
    service: 'optimisation',
    datasetId: null,
    targetColumn: null,
    baselineColumn: null,
    covariateColumns: [],
    algorithmIds: ['milp'],
    kpiIds: [],
    forecastHorizonDays: 1,
    status: 'completed',
    progressPct: 100,
    logs: [],
    results: {
      metrics,
      aggregatorChartData: [
        { t: '00:00', netLoad: 12 },
        { t: '01:00', netLoad: 10 },
      ],
    },
    errorMessage: null,
    createdAt: '2026-01-01T00:00:00Z',
    completedAt: '2026-01-01T00:05:00Z',
    durationSec: 300,
  }
}

function makeDemoRun(experiment: Experiment): DemoRun {
  return {
    id: experiment.id,
    expId: `EXP-${experiment.id}`,
    name: experiment.name,
    service: experiment.service,
    status: experiment.status,
    kpi: '€100.00',
    kpiLabel: 'energy cost',
    when: 'Just now',
    duration: '5m',
    experiment,
  }
}

describe('CompareView', () => {
  const baselineExp = makeExperiment(101, 'Rule-based baseline', {
    total_cost_eur: 125,
    self_sufficiency_pct: 40,
    peak_reduction_pct: 12,
    aggregator_margin_eur: 20,
    grid_import_kwh: 500,
    peak_import_kw: 40,
  })
  const milpExp = makeExperiment(102, 'MILP optimal', {
    total_cost_eur: 100,
    self_sufficiency_pct: 50,
    peak_reduction_pct: 18.5,
    aggregator_margin_eur: 25,
    grid_import_kwh: 450,
    peak_import_kw: 32,
  })

  beforeEach(() => {
    vi.clearAllMocks()
    useExperimentsV2.setState({ compareSel: [101, 102] })
    mockUseDemoRuns.mockReturnValue({
      runs: [makeDemoRun(baselineExp), makeDemoRun(milpExp)],
      loading: false,
      error: null,
      reload: vi.fn(),
    })
    mockGetExperiment.mockImplementation((id: number) =>
      Promise.resolve(id === 101 ? baselineExp : milpExp),
    )
  })

  it('pins the first selected run as baseline, renders per-cell deltas, and allows switching baseline', async () => {
    render(<CompareView token="test-token" />)

    await waitFor(() => {
      expect(mockGetExperiment).toHaveBeenCalledWith(101, 'test-token')
      expect(mockGetExperiment).toHaveBeenCalledWith(102, 'test-token')
    })

    expect(screen.getByText('Baseline')).toBeInTheDocument()
    expect(screen.getByTestId('compare-delta-self_sufficiency_pct-102')).toHaveTextContent('Δ +10.0 pp')
    expect(screen.getByTestId('compare-delta-grid_import_kwh-102')).toHaveTextContent('Δ −50.0 (−10.0%)')
    expect(screen.queryByTestId('compare-delta-grid_import_kwh-101')).not.toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: /Set baseline: MILP optimal/i }))

    expect(screen.getByTestId('compare-delta-self_sufficiency_pct-101')).toHaveTextContent('Δ −10.0 pp')
    expect(screen.getByTestId('compare-delta-grid_import_kwh-101')).toHaveTextContent('Δ +50.0 (+11.1%)')
    expect(screen.queryByTestId('compare-delta-grid_import_kwh-102')).not.toBeInTheDocument()
  })

  it('shows a recoverable warning alert with Retry when getExperiment fails and recovers on retry', async () => {
    mockGetExperiment.mockImplementationOnce(() => Promise.resolve(baselineExp))
    mockGetExperiment.mockImplementationOnce(() => Promise.reject(new Error('Network error')))

    render(<CompareView token="test-token" />)

    await waitFor(() => {
      expect(screen.getByRole('alert')).toBeInTheDocument()
    })
    const alert = screen.getByRole('alert')
    expect(within(alert).getByText('Some run details could not be loaded')).toBeInTheDocument()
    expect(within(alert).getByText(/EXP-102/)).toBeInTheDocument()
    // Comparison table still renders available runs even when one detail fetch fails
    expect(screen.getByTestId('compare-delta-grid_import_kwh-102')).toHaveTextContent('Δ −50.0 (−10.0%)')

    mockGetExperiment.mockImplementationOnce(() => Promise.resolve(milpExp))
    fireEvent.click(screen.getByRole('button', { name: /Retry/i }))

    await waitFor(() => {
      expect(screen.queryByText('Some run details could not be loaded')).not.toBeInTheDocument()
    })
  })

  it.each([[false], [true]])('calls the lowest energy cost the best when the runs had the same prices: %s', async (same) => {
    const energyPrices = { source: 'flat' as const, importEurPerKwh: 0.25, exportEurPerKwh: 0.08 }
    const runs = [baselineExp, milpExp].map((run) => (same ? { ...run, results: { ...run.results!, energyPrices } } : run))
    mockUseDemoRuns.mockReturnValue({ runs: runs.map(makeDemoRun), loading: false, error: null, reload: vi.fn() })
    mockGetExperiment.mockImplementation(async (id: number) => runs.find((run) => run.id === id))
    render(<CompareView token="test-token" />)
    await waitFor(() => expect(mockGetExperiment).toHaveBeenCalledTimes(2))

    const row = (name: string) => screen.getByRole('cell', { name }).closest('tr')!
    expect(row('Grid import').querySelector('svg')).toBeInTheDocument()
    expect(row('Energy cost').querySelectorAll('svg')).toHaveLength(same ? 1 : 0)
    expect(screen.getByTestId('compare-delta-total_cost_eur-102')).toHaveTextContent('Δ −25.00 (−20.0%)')
    expect(screen.queryAllByText(/no energy cost is marked/)).toHaveLength(same ? 0 : 1)
  })

  it('says the runs could not be loaded instead of that there are none', () => {
    mockUseDemoRuns.mockReturnValue({ runs: [], loading: false, error: 'offline', refresh: vi.fn() })
    render(<CompareView token="test-token" />)
    expect(screen.getByText('Runs could not be loaded')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Try again' })).toBeInTheDocument()
  })

  it('renders an empty-state CTA linking to /optimization/new when there are no completed runs', () => {
    useExperimentsV2.setState({ compareSel: [] })
    mockUseDemoRuns.mockReturnValue({
      runs: [],
      loading: false,
      error: null,
      reload: vi.fn(),
    })

    render(<CompareView token="test-token" />)

    expect(screen.getByText('No completed runs to compare yet.')).toBeInTheDocument()
    const ctaLink = screen.getByRole('link', { name: /New optimization run/i })
    expect(ctaLink).toHaveAttribute('href', '/optimization/new')
  })
})
