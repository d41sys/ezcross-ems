import { beforeEach, describe, expect, it, vi } from 'vitest'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { ExplanationArtifact, ExplanationBlock } from '@/types/explanation-artifact'

const mockListExplanations = vi.fn()
const mockTriggerExplanation = vi.fn()
const mockGetExplanationBlock = vi.fn()

vi.mock('@/lib/api/experiment-explanations', () => ({
  listExplanations: (...args: unknown[]) => mockListExplanations(...args),
  triggerExplanation: (...args: unknown[]) => mockTriggerExplanation(...args),
  getExplanationBlock: (...args: unknown[]) => mockGetExplanationBlock(...args),
}))

const mockReplace = vi.fn()
const mockPush = vi.fn()
let currentSearchParams = new URLSearchParams()
vi.mock('next/navigation', () => ({
  useRouter: () => ({ replace: mockReplace, push: mockPush }),
  useSearchParams: () => currentSearchParams,
}))

const mockUseExperimentRun = vi.fn()
vi.mock('@/components/forecasting/results/use-experiment-run', () => ({
  useExperimentRun: (...args: unknown[]) => mockUseExperimentRun(...args),
}))

vi.mock('@/components/forecasting/forecast-results-view', () => ({
  ForecastResultsView: ({ experiment }: { experiment: { id: number } }) => (
    <div data-testid="forecast-results-view">Forecast results for run #{experiment.id}</div>
  ),
}))

vi.mock('@/components/explanation-lab/explanation-lab', () => ({
  ExplanationLab: ({
    artifacts,
    onGenerate,
  }: {
    artifacts: ExplanationArtifact[]
    onGenerate?: () => Promise<void>
  }) => (
    <div data-testid="explanation-lab">
      <span data-testid="lab-versions">
        {artifacts.length === 0 ? 'empty' : artifacts.map((a) => `v${a.version}`).join(',')}
      </span>
      <button type="button" onClick={() => void onGenerate?.()}>
        Lab generate
      </button>
    </div>
  ),
}))

vi.mock('@/lib/api/forecast-tasks', () => ({
  getForecastTask: vi.fn().mockResolvedValue(null),
  runForecastTask: vi.fn(),
}))

vi.mock('@/lib/api/experiments', () => ({
  exportExperimentResults: vi.fn(),
}))

import { RunExplanationCard } from '@/components/forecasting/results/run-explanation-card'
import { ForecastRunView } from '@/components/forecasting/results/forecast-run-view'

function makeArtifact(overrides: Partial<ExplanationArtifact> = {}): ExplanationArtifact {
  return {
    id: 101,
    experiment_id: 42,
    workspace_id: 7,
    version: 1,
    workload: 'forecasting',
    target: 'Realisatie [kWh]',
    scope: 'global',
    provider: 'temporal_perturbation',
    method_version: '1.0',
    status: 'ready',
    quality_summary: {
      mae: { value: 1.25, direction: 'lower_is_better' },
      rmse: { value: 1.8, direction: 'lower_is_better' },
      coverage_p10_p90: { value: 0.82, direction: 'higher_is_better' },
    },
    error: null,
    created_at: '2026-12-06T07:00:00Z',
    ...overrides,
  }
}

function makeDriverBlock(artifactId = 101): ExplanationBlock {
  return {
    id: 1,
    artifact_id: artifactId,
    block_id: 'driver_ranking',
    kind: 'driver_ranking',
    method: 'association_correlation',
    target: 'Realisatie [kWh]',
    units: 'correlation',
    scope: 'global',
    inline_payload: {
      features: [
        { feature: 'temperature_2m', importance: 0.874 },
        { feature: 'solar_irradiance', importance: 0.612 },
      ],
      association_note:
        'Absolute Pearson correlation with the target over the validation window; association, not causal attribution.',
    },
    payload_ref: null,
    quality: { method: 'association', causal: false, sample_count: 96 },
    provenance: {},
  }
}

function makeResidualsBlock(artifactId = 101): ExplanationBlock {
  return {
    id: 2,
    artifact_id: artifactId,
    block_id: 'residuals',
    kind: 'residuals',
    method: 'direct_residual',
    target: 'Realisatie [kWh]',
    units: 'kWh',
    scope: 'global',
    inline_payload: {
      series: [{ t: 'D1 00:00', actual: 10, forecasted: 11, error: 1 }],
      summary: { mae: 1.25, rmse: 1.8, mean_error: 0.1, max_abs_error: 2.5 },
    },
    payload_ref: null,
    quality: { sample_count: 1 },
    provenance: {},
  }
}

function makeUncertaintyBlock(artifactId = 101): ExplanationBlock {
  return {
    id: 3,
    artifact_id: artifactId,
    block_id: 'uncertainty',
    kind: 'uncertainty',
    method: 'quantile_band',
    target: 'Realisatie [kWh]',
    units: 'kWh',
    scope: 'global',
    inline_payload: {
      series: [],
      summary: { mean_interval_width: 4.5, coverage_p10_p90: 0.82 },
    },
    payload_ref: null,
    quality: { sample_count: 1 },
    provenance: {},
  }
}

describe('RunExplanationCard', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mockGetExplanationBlock.mockImplementation((artifactId: number, blockId: string) => {
      if (blockId === 'driver_ranking') return Promise.resolve(makeDriverBlock(artifactId))
      if (blockId === 'residuals') return Promise.resolve(makeResidualsBlock(artifactId))
      if (blockId === 'uncertainty') return Promise.resolve(makeUncertaintyBlock(artifactId))
      return Promise.reject(new Error('Not found'))
    })
  })

  it('renders stored explanation blocks with feature contributions, badges and quality summary', async () => {
    mockListExplanations.mockResolvedValue([makeArtifact()])

    render(<RunExplanationCard experimentId={42} token="test-token" unit="kWh" />)

    expect(await screen.findByText('Ready')).toBeInTheDocument()
    expect(screen.getByText('Temporal Perturbation')).toBeInTheDocument()
    expect(screen.getByText('v1')).toBeInTheDocument()

    const driversList = await screen.findByRole('list', { name: 'Feature driver contributions' })
    expect(within(driversList).getByText('Temperature 2m')).toBeInTheDocument()
    expect(within(driversList).getByText('0.874')).toBeInTheDocument()
    expect(within(driversList).getByText('Solar Irradiance')).toBeInTheDocument()
    expect(within(driversList).getByText('0.612')).toBeInTheDocument()

    expect(screen.getByText('1.25 kWh')).toBeInTheDocument()
    expect(screen.getByText('82.0%')).toBeInTheDocument()
    expect(screen.getByText(/non-causal association/i)).toBeInTheDocument()
    expect(mockListExplanations).toHaveBeenCalledWith(42, 'test-token')
  })

  it('shows an actionable Generate button when no explanation is stored and displays the generated artifact', async () => {
    const user = userEvent.setup()
    mockListExplanations
      .mockResolvedValueOnce([])
      .mockResolvedValueOnce([makeArtifact({ id: 202, version: 1 })])
    mockTriggerExplanation.mockResolvedValue({ artifact_id: 202, status: 'ready', version: 1 })

    render(<RunExplanationCard experimentId={42} token="test-token" />)

    const generateButton = await screen.findByRole('button', { name: /generate explanation/i })
    await user.click(generateButton)

    await waitFor(() => {
      expect(mockTriggerExplanation).toHaveBeenCalledWith(42, 'test-token', false)
    })

    expect(await screen.findByText('Ready')).toBeInTheDocument()
    expect(await screen.findByText('Temperature 2m')).toBeInTheDocument()
  })

  it('refreshes an existing explanation with force=true and renders the new version', async () => {
    const user = userEvent.setup()
    mockListExplanations
      .mockResolvedValueOnce([makeArtifact({ id: 101, version: 1 })])
      .mockResolvedValueOnce([makeArtifact({ id: 102, version: 2 })])
    mockTriggerExplanation.mockResolvedValue({ artifact_id: 102, status: 'ready', version: 2 })

    render(<RunExplanationCard experimentId={42} token="test-token" />)

    expect(await screen.findByText('v1')).toBeInTheDocument()
    const refreshButton = screen.getByRole('button', { name: 'Refresh explanation' })
    await user.click(refreshButton)

    await waitFor(() => {
      expect(mockTriggerExplanation).toHaveBeenCalledWith(42, 'test-token', true)
    })
    expect(await screen.findByText('v2')).toBeInTheDocument()
  })

  it('surfaces an accessible alert when fetching stored explanations fails', async () => {
    mockListExplanations.mockRejectedValue(new Error('503 Service Unavailable'))

    render(<RunExplanationCard experimentId={42} token="test-token" />)

    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent(/503 Service Unavailable/i)
  })

  it('surfaces an accessible alert when generating an explanation fails', async () => {
    const user = userEvent.setup()
    mockListExplanations.mockResolvedValue([])
    mockTriggerExplanation.mockRejectedValue(new Error('Workspace required'))

    render(<RunExplanationCard experimentId={42} token="test-token" />)

    const generateButton = await screen.findByRole('button', { name: /generate explanation/i })
    await user.click(generateButton)

    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent(/Workspace required/i)
  })

  it('preserves the failure alert when refreshing a run that already has a ready v1 artifact fails', async () => {
    const user = userEvent.setup()
    const v1Ready = makeArtifact({ id: 101, version: 1, status: 'ready' })
    const v2Failed = makeArtifact({
      id: 102,
      version: 2,
      status: 'failed',
      error: 'Validation window has insufficient rows',
    })
    mockListExplanations
      .mockResolvedValueOnce([v1Ready])
      .mockResolvedValueOnce([v2Failed, v1Ready])
    mockTriggerExplanation.mockResolvedValue({
      artifact_id: 102,
      status: 'failed',
      version: 2,
      error: 'Validation window has insufficient rows',
    })

    render(<RunExplanationCard experimentId={42} token="test-token" />)

    expect(await screen.findByText('v1')).toBeInTheDocument()
    const refreshButton = screen.getByRole('button', { name: 'Refresh explanation' })
    await user.click(refreshButton)

    await waitFor(() => {
      expect(mockTriggerExplanation).toHaveBeenCalledWith(42, 'test-token', true)
      expect(mockListExplanations).toHaveBeenCalledTimes(2)
    })

    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent(
      /Explanation generation failed: Validation window has insufficient rows/i,
    )
    expect(screen.getByText('v1')).toBeInTheDocument()
  })
})

describe('ForecastRunView explanation integration', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    currentSearchParams = new URLSearchParams()
    mockListExplanations.mockResolvedValue([makeArtifact()])
    mockGetExplanationBlock.mockImplementation((artifactId: number, blockId: string) => {
      if (blockId === 'driver_ranking') return Promise.resolve(makeDriverBlock(artifactId))
      if (blockId === 'residuals') return Promise.resolve(makeResidualsBlock(artifactId))
      if (blockId === 'uncertainty') return Promise.resolve(makeUncertaintyBlock(artifactId))
      return Promise.reject(new Error('Not found'))
    })
    mockUseExperimentRun.mockReturnValue({
      token: 'test-token',
      experiment: {
        id: 42,
        name: 'Forecast Run 42',
        service: 'forecasting',
        status: 'completed',
        algorithmIds: ['tide'],
        kpiIds: ['mae'],
        covariateColumns: ['temperature_2m'],
        forecastHorizonDays: 1,
        createdAt: '2026-12-06T06:00:00Z',
        completedAt: '2026-12-06T06:01:00Z',
        durationSec: 60,
        logs: [],
      },
      results: {
        forecastRows: [],
        metrics: { mae: 1.25 },
      },
      drift: null,
      explanations: [makeArtifact()],
      setExplanations: vi.fn(),
      error: null,
      setError: vi.fn(),
      reloading: false,
      reload: vi.fn(),
      generatingExplanation: false,
      explanationError: null,
      generateExplanations: vi.fn(),
    })
  })

  it('renders RunExplanationCard next to ForecastResultsView on the default Overview tab', async () => {
    render(<ForecastRunView runId={42} />)

    expect(screen.getByTestId('forecast-results-view')).toBeInTheDocument()
    expect(await screen.findByText('Run explanation')).toBeInTheDocument()
    expect(await screen.findByText('Temperature 2m')).toBeInTheDocument()
    expect(screen.getByText('0.874')).toBeInTheDocument()
  })

  it('does not shadow ExplanationLab updates after RunExplanationCard loads empty or v1 artifacts', async () => {
    const user = userEvent.setup()
    let runArtifacts: ExplanationArtifact[] = []
    const setExplanations = vi.fn((next: ExplanationArtifact[]) => {
      runArtifacts = next
    })
    const generateExplanations = vi.fn(async () => {
      runArtifacts = [makeArtifact({ id: 202, version: 2 }), makeArtifact({ id: 101, version: 1 })]
    })

    const makeRunState = () => ({
      token: 'test-token',
      experiment: {
        id: 42,
        name: 'Forecast Run 42',
        service: 'forecasting',
        status: 'completed',
        algorithmIds: ['tide'],
        kpiIds: ['mae'],
        covariateColumns: ['temperature_2m'],
        forecastHorizonDays: 1,
        createdAt: '2026-12-06T06:00:00Z',
        completedAt: '2026-12-06T06:01:00Z',
        durationSec: 60,
        logs: [],
      },
      results: {
        forecastRows: [],
        metrics: { mae: 1.25 },
      },
      drift: null,
      explanations: runArtifacts,
      setExplanations,
      error: null,
      setError: vi.fn(),
      reloading: false,
      reload: vi.fn(),
      generatingExplanation: false,
      explanationError: null,
      generateExplanations,
    })

    // 1. Overview mounts with empty explanations -> RunExplanationCard syncs [] via run.setExplanations
    mockListExplanations.mockResolvedValueOnce([])
    mockUseExperimentRun.mockImplementation(makeRunState)
    const { rerender } = render(<ForecastRunView runId={42} />)

    expect(await screen.findByRole('button', { name: /generate explanation/i })).toBeInTheDocument()
    expect(setExplanations).toHaveBeenCalledWith([])

    // 2. Switch to Explanation lab tab and click Generate -> updates run.explanations to [v2, v1]
    currentSearchParams = new URLSearchParams('view=explanation')
    rerender(<ForecastRunView runId={42} />)
    expect(screen.getByTestId('lab-versions')).toHaveTextContent('empty')

    await user.click(screen.getByRole('button', { name: 'Lab generate' }))
    expect(generateExplanations).toHaveBeenCalledTimes(1)

    // 3. Re-render with updated hook state -> ExplanationLab & tab badge immediately show v2,v1 (not stuck on [])
    rerender(<ForecastRunView runId={42} />)
    expect(screen.getByTestId('lab-versions')).toHaveTextContent('v2,v1')
    expect(screen.getByRole('tab', { name: /explanation lab/i })).toHaveTextContent('2')
  })
})
