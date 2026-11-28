import { describe, expect, it, vi, beforeEach } from 'vitest'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import ForecastRunPage from '@/app/(dashboard)/forecasting/[taskId]/result/[runId]/page'
import type { Experiment } from '@/lib/api/experiments'

const rows = Array.from({ length: 48 }, (_, i) => ({
  timestamp: `2026-05-${String(14 + Math.floor(i / 24)).padStart(2, '0')}T${String(i % 24).padStart(2, '0')}:00:00`,
  actual: 100 + i,
  forecasted: 102 + i,
  temperature_c: 12,
  model_version: 'seasonal-naive-24h',
}))

const COMPLETED: Experiment = {
  id: 88,
  name: 'Campus load - Forecast Run',
  environmentId: 1,
  environmentName: 'Campus',
  engineId: 'ezcross',
  engineName: 'ezcross',
  service: 'forecasting',
  datasetId: 3,
  targetColumn: 'load_kw',
  baselineColumn: null,
  covariateColumns: ['temperature_c'],
  forecastTaskId: 12,
  forecastType: 'electric_demand',
  algorithmIds: ['tide'],
  kpiIds: ['rmse', 'mae'],
  status: 'completed',
  progressPct: 100,
  logs: ['[09:00:01] Loading environment data...', '[09:00:40] Forecast completed'],
  results: {
    metrics: { rmse: 1 },
    chartData: [],
    rawOutput: '',
    forecastRows: rows,
    // The runner sends snake_case forecast config.
    ...({ forecast_config: { model_name: 'Innova TiDE Load', model_version: 3, forecast_horizon_steps: 96, resolution_minutes: 15, series_roles: ['load', 'price'] } } as object),
  },
  errorMessage: null,
  createdAt: '2026-05-14T00:00:00Z',
  completedAt: '2026-05-14T00:01:00Z',
  durationSec: 60,
  forecastHorizonDays: 2,
}

let mockExperiment: Experiment = COMPLETED
const { pushMock, runForecastTaskMock, setHeaderStateMock } = vi.hoisted(() => ({
  pushMock: vi.fn(),
  runForecastTaskMock: vi.fn(),
  setHeaderStateMock: vi.fn(),
}))

beforeEach(() => {
  mockExperiment = COMPLETED
  pushMock.mockReset()
  runForecastTaskMock.mockReset()
  runForecastTaskMock.mockResolvedValue({ experiment_id: 91, status: 'queued', name: 'Campus load' })
  setHeaderStateMock.mockReset()
})

vi.mock('next/navigation', () => ({
  useParams: () => ({ taskId: '12', runId: '88' }),
  useSearchParams: () => new URLSearchParams(),
  useRouter: () => ({ replace: vi.fn(), push: pushMock }),
}))

vi.mock('next-auth/react', () => ({
  useSession: () => ({ data: { user: { accessToken: 'token' } } }),
}))

vi.mock('@/components/layout', () => ({
  DashboardPageShell: ({ children }: { children: React.ReactNode }) => <main>{children}</main>,
  useHeaderState: () => ({ setHeaderState: setHeaderStateMock, clearHeaderState: vi.fn() }),
}))

vi.mock('@/lib/api/experiments', async (importOriginal) => ({
  ...(await importOriginal<object>()),
  getExperiment: vi.fn(async () => mockExperiment),
  getExperimentResults: vi.fn(async () => mockExperiment.results),
  getExperimentDrift: vi.fn(async () => null),
}))

vi.mock('@/lib/api/forecast-tasks', async (importOriginal) => ({
  ...(await importOriginal<object>()),
  getForecastTask: vi.fn(async () => ({ id: 12, name: 'Campus load', forecast_type: 'electric_demand' })),
  runForecastTask: runForecastTaskMock,
}))

vi.mock('@/lib/api/experiment-explanations', () => ({
  listExplanations: vi.fn(async () => []),
  triggerExplanation: vi.fn(),
  getExplanationBlock: vi.fn(async () => null),
}))

vi.mock('@/components/charts/echarts-base', () => ({
  EChartsBase: () => <div data-testid="echarts" />,
}))

describe('forecast run page', () => {
  it('goes back to its forecasting task, never to experiments', async () => {
    render(<ForecastRunPage />)
    const back = await screen.findByRole('link', { name: /Campus load/ })
    expect(back).toHaveAttribute('href', '/forecasting/12')
    expect(screen.getByText('Run #88')).toBeInTheDocument()
    await waitFor(() => expect(setHeaderStateMock).toHaveBeenCalledWith({ parentTitle: 'Campus load' }))
    expect(screen.queryByRole('link', { name: /experiments/i })).toBeNull()
  })

  it('scores the full validation rows, not the stored summary', async () => {
    render(<ForecastRunPage />)
    // RMSE and MAE recomputed from the 48 rows (constant +2 error), not the stored summary (rmse 1).
    expect((await screen.findAllByText('2.00')).length).toBeGreaterThanOrEqual(2)
    expect(screen.queryByText('1.00')).toBeNull()
  })

  it('shows model evidence from snake_case forecast config', async () => {
    render(<ForecastRunPage />)
    expect(await screen.findByText('Innova TiDE Load')).toBeInTheDocument()
    expect(screen.getByText('v3')).toBeInTheDocument()
    expect(screen.getByText('96 steps')).toBeInTheDocument()
    expect(screen.getByText('15 min')).toBeInTheDocument()
    expect(screen.getByText('load, price')).toBeInTheDocument()
  })

  it('opens every forecasted row in a dialog', async () => {
    const user = userEvent.setup()
    render(<ForecastRunPage />)
    await user.click(await screen.findByRole('button', { name: 'View all rows' }))
    const sheet = await screen.findByRole('dialog')
    expect(within(sheet).getByText('48 rows × 5 columns', { exact: false })).toBeInTheDocument()
    expect(within(sheet).getByRole('columnheader', { name: 'temperature_c' })).toBeInTheDocument()
    expect(within(sheet).getAllByText('seasonal-naive-24h')).toHaveLength(48)
  })

  it('hides a legacy one-day chart when the requested horizon is longer', async () => {
    mockExperiment = {
      ...COMPLETED,
      forecastHorizonDays: 60,
      results: {
        metrics: { rmse: 1 },
        rawOutput: '',
        chartData: Array.from({ length: 24 }, (_, h) => ({ t: `${String(h).padStart(2, '0')}:00`, forecasted: 2, actual: 2.1 })),
      },
    }
    render(<ForecastRunPage />)
    expect(await screen.findByText(/contains only 1 day\(s\) of legacy forecast chart data/i)).toBeInTheDocument()
    expect(screen.queryByText('Forecast vs actual')).toBeNull()
    expect(screen.queryByRole('button', { name: 'View all rows' })).toBeNull()
  })

  it('lets a failed run be retried or its task edited', async () => {
    mockExperiment = {
      ...COMPLETED,
      status: 'failed',
      progressPct: 55,
      results: null,
      errorMessage: 'Dataset file not found: uploads/load.csv',
      logs: ['[23:30:05] Loading environment data...', '[23:30:05] Running dataset-backed forecasting workflow'],
    }
    const user = userEvent.setup()
    render(<ForecastRunPage />)
    expect(await screen.findByText('Dataset file not found: uploads/load.csv')).toBeInTheDocument()
    expect(screen.getByText('Failed while training')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /Edit task/ })).toHaveAttribute('href', '/forecasting/12')

    await user.click(screen.getByRole('button', { name: /Retry run/ }))
    expect(runForecastTaskMock).toHaveBeenCalledWith(12, 'token')
    await waitFor(() => expect(pushMock).toHaveBeenCalledWith('/forecasting/12/result/91'))
  })

  it('reports a run that belongs to another task as not found', async () => {
    mockExperiment = { ...COMPLETED, forecastTaskId: 99 }
    render(<ForecastRunPage />)
    expect(await screen.findByText('Forecast run not found for this task.')).toBeInTheDocument()
  })
})
