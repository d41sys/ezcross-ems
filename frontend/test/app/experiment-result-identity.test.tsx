import { describe, expect, it, vi, beforeEach } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import ExperimentResultsPage from '@/app/(dashboard)/experiments/[id]/results/page'
import type { Experiment } from '@/lib/api/experiments'

const COMPLETED_EXPERIMENT: Experiment = {
  id: 42,
  name: 'Stability test',
  environmentId: 1,
  environmentName: 'Building A',
  engineId: 'ezcross',
  engineName: 'ezcross',
  service: 'forecasting',
  datasetId: 1,
  targetColumn: 'load_kw',
  baselineColumn: null,
  covariateColumns: [],
  algorithmIds: ['tide'],
  kpiIds: ['rmse'],
  status: 'completed',
  progressPct: 100,
  logs: [],
  results: {
    metrics: { rmse: 0.1 },
    chartData: [],
    rawOutput: '{}',
  },
  errorMessage: null,
  createdAt: '2026-05-14T00:00:00Z',
  completedAt: '2026-05-14T00:01:00Z',
  durationSec: 60,
  forecastHorizonDays: 1,
}

const READY_EXPLANATION = {
  id: 7,
  experiment_id: 42,
  workspace_id: 1,
  version: 1,
  workload: 'forecasting',
  target: 'load_kw',
  scope: 'baseline',
  provider: 'local',
  method_version: '1.0',
  status: 'ready' as const,
  quality_summary: null,
  error: null,
  created_at: '2026-05-14T00:02:00Z',
}

let mockExperiment = COMPLETED_EXPERIMENT
const searchParams = new URLSearchParams()
const { replaceMock, listExplanationsMock, triggerExplanationMock } = vi.hoisted(() => ({
  replaceMock: vi.fn(),
  listExplanationsMock: vi.fn(),
  triggerExplanationMock: vi.fn(),
}))

beforeEach(() => {
  mockExperiment = COMPLETED_EXPERIMENT
  replaceMock.mockReset()
  listExplanationsMock.mockReset()
  listExplanationsMock.mockImplementation(async () =>
    listExplanationsMock.mock.calls.length > 1 ? [READY_EXPLANATION] : [],
  )
  triggerExplanationMock.mockReset()
  triggerExplanationMock.mockResolvedValue({ artifact_id: 7, status: 'queued', version: 1 })
})

vi.mock('next/navigation', () => ({
  useParams: () => ({ id: '42' }),
  useSearchParams: () => searchParams,
  useRouter: () => ({ replace: replaceMock, push: vi.fn() }),
}))

vi.mock('next-auth/react', () => ({
  useSession: () => ({ data: { user: { accessToken: 'token' } } }),
}))

vi.mock('@/components/layout', () => ({
  DashboardPageShell: ({ children }: { children: React.ReactNode }) => <main>{children}</main>,
  ResultsLoadingShell: ({ label }: { label: string }) => <main aria-busy="true">{label}</main>,
}))

vi.mock('@/lib/api/experiments', async (importOriginal) => ({
  ...(await importOriginal<object>()),
  getExperiment: vi.fn(async () => mockExperiment),
  getExperimentResults: vi.fn(async () => mockExperiment.results),
  getExperimentDrift: vi.fn(async () => null),
}))

vi.mock('@/lib/api/experiment-explanations', () => ({
  listExplanations: listExplanationsMock,
  triggerExplanation: triggerExplanationMock,
  getExplanationBlock: vi.fn(async () => null),
}))

vi.mock('@/components/charts/echarts-base', () => ({
  EChartsBase: () => <div data-testid="echarts" />,
}))

describe('legacy experiment results route', () => {
  it('moves optimisation runs to the optimization results page', async () => {
    mockExperiment = { ...COMPLETED_EXPERIMENT, service: 'optimisation' }
    render(<ExperimentResultsPage />)
    await waitFor(() => expect(replaceMock).toHaveBeenCalledWith('/optimization/run/42'))
  })

  it('moves task-owned forecast runs under their forecasting task', async () => {
    mockExperiment = { ...COMPLETED_EXPERIMENT, forecastTaskId: 12 }
    render(<ExperimentResultsPage />)
    await waitFor(() => expect(replaceMock).toHaveBeenCalledWith('/forecasting/12/result/42'))
  })

  it('renders a stand-alone forecast run with a back link to forecasting', async () => {
    render(<ExperimentResultsPage />)
    expect(await screen.findByText('Run #42')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /Forecasting/ })).toHaveAttribute('href', '/forecasting')
    expect(replaceMock).not.toHaveBeenCalled()
  })

  it('shows the error of a failed run next to its log', async () => {
    mockExperiment = {
      ...COMPLETED_EXPERIMENT,
      status: 'failed',
      errorMessage: 'Celery worker timed out after 300s',
      logs: ['Queued', 'Running forecast', 'Connection lost'],
    }
    render(<ExperimentResultsPage />)
    expect(await screen.findByText('Celery worker timed out after 300s')).toBeInTheDocument()
    expect(screen.getByRole('log', { name: 'Execution log' })).toHaveTextContent('Connection lost')
  })

  it('offers a reload when a completed run has no result payload yet', async () => {
    mockExperiment = { ...COMPLETED_EXPERIMENT, results: null }
    render(<ExperimentResultsPage />)
    expect(await screen.findByText('Results are still being finalized.')).toBeInTheDocument()

    mockExperiment = COMPLETED_EXPERIMENT
    fireEvent.click(screen.getByRole('button', { name: 'Reload result' }))
    expect(await screen.findByRole('tab', { name: 'Overview' })).toBeInTheDocument()
  })

  it('generates explanations from the empty Explanation Lab state', async () => {
    searchParams.set('view', 'explanation')
    const user = userEvent.setup()
    render(<ExperimentResultsPage />)
    await user.click(await screen.findByRole('button', { name: 'Generate explanations' }))
    await waitFor(() => {
      expect(triggerExplanationMock).toHaveBeenCalledWith(42, 'token')
      expect(screen.getByRole('radio', { name: 'Guided' })).toBeInTheDocument()
    })
    searchParams.delete('view')
  })
})
