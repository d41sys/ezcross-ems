import { act, render, renderHook, screen, fireEvent, waitFor } from '@testing-library/react'
import { afterEach, describe, it, expect, vi } from 'vitest'
import { ForecastingOverview } from '@/components/forecasting/forecasting-overview'
import { ForecastingWorkbench } from '@/components/forecasting/forecasting-workbench'
import * as forecastTasks from '@/lib/api/forecast-tasks'
import type { ForecastTask } from '@/lib/api/forecast-tasks'
import { useForecastWorkbench } from '@/components/forecasting/use-forecast-workbench'
import { getDatasets } from '@/lib/api/datasets'

const push = vi.fn()

// Mock next/navigation
vi.mock('next/navigation', () => ({
  useRouter: () => ({
    push,
    replace: vi.fn(),
  }),
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}))

// Mock API calls
vi.mock('@/lib/api/forecast-tasks', async () => {
  const actual = await vi.importActual<typeof forecastTasks>('@/lib/api/forecast-tasks')
  return {
    ...actual,
    createForecastTask: vi.fn().mockResolvedValue({ id: 99, name: 'Created Task' }),
    updateForecastTask: vi.fn().mockResolvedValue({ id: 99, name: 'Updated Task' }),
    deleteForecastTask: vi.fn().mockResolvedValue(undefined),
    runForecastTask: vi.fn().mockResolvedValue({ experiment_id: 101, status: 'queued' }),
    getForecastModelCatalog: vi.fn().mockResolvedValue({
      engines: [{ id: 'ezcross', name: 'ezcross-engine', description: 'Engine' }],
      models: [{ id: 'auto', engine_id: 'ezcross', name: 'Automatic selection', description: '', available: true, unavailable_reason: null, supports_quantiles: true, lookback: null, params: [], required_covariates: [], training_period: null }],
      auto: { candidates: ['seasonal_naive'] },
    }),
    listForecastTaskRuns: vi.fn().mockResolvedValue([]),
    getForecastSeries: vi.fn().mockResolvedValue({ days: [], columns: [], timezone: 'UTC' }),
    crawlHistoricalData: vi.fn().mockResolvedValue({
      dataset_id: 42,
      status: 'profiled',
      eda_profile: {
        row_count: 100,
        series_count: 1,
        resolution: '1h',
        duration: '14 days',
        time_coverage: { start: '2026-01-01', end: '2026-01-15', span_hours: 336 },
        missing_percentage: 0,
        duplicate_timestamps: 0,
        outlier_count: 0,
        daily_seasonality: true,
        weekly_seasonality: false,
        detected_seasonality: ['24h cycle'],
        quality: { missing_values: 0, duplicates: 0, gaps: 0, constant_columns: [], parse_failures: 0, outliers: 0 },
        correlations: [{ feature: 'temperature', correlation: 0.85 }],
        line_chart: [{ timestamp: '2026-01-01T00:00:00Z', value: 45 }],
      },
    }),
  }
})

vi.mock('@/lib/api/datasets', () => ({
  getDatasets: vi.fn().mockResolvedValue([
    { id: 1, name: 'Building Metering CSV', category: 'DEMAND' },
  ]),
  getDataset: vi.fn().mockResolvedValue({
    id: 1,
    name: 'Building Metering CSV',
    category: 'DEMAND',
    metadata_: { columns: ['timestamp', 'power_kw'] },
  }),
}))

vi.mock('@/components/charts/energy-time-series-chart', () => ({
  EnergyTimeSeriesChart: () => <div data-testid="energy-time-series-chart" />,
  DayNavigator: () => <div data-testid="day-navigator" />,
  formatDayTitle: (date: string) => date,
}))

vi.mock('@/components/charts/echarts-base', () => ({
  EChartsBase: () => <div data-testid="echarts-base" />,
}))

vi.mock('@/lib/api/experiments', () => ({
  getExperimentResults: vi.fn().mockResolvedValue({ forecastRows: [] }),
  deleteExperiment: vi.fn().mockResolvedValue(undefined),
  getExperiments: vi.fn().mockResolvedValue([
    {
      id: 88,
      name: 'Electric Demand Trial',
      service: 'forecasting',
      status: 'completed',
      targetRole: 'electric_demand',
      algorithmIds: ['lstm'],
      results: {
        valid_through: new Date(Date.now() + 86400000).toISOString(),
        horizon_hours: 24,
        p10: [10, 11],
        p50: [15, 16],
        p90: [20, 21],
      },
    },
  ]),
}))

afterEach(() => {
  vi.clearAllMocks()
})

describe('Forecasting Workbench UI Suite', () => {
  const sampleTask: ForecastTask = {
    id: 1,
    workspace_id: 1,
    owner_id: 1,
    name: 'District Load Model',
    forecast_type: 'electric_demand',
    historical_source: { kind: 'api', provider: 'ioe' },
    start_date: '2026-05-01T00:00:00Z',
    end_date: '2026-05-15T00:00:00Z',
    dataset_id: 1,
    target_column: 'power_kw',
    timestamp_column: 'timestamp',
    series_id_column: null,
    column_mappings: {},
    eda_profile: {
      row_count: 336,
      series_count: 1,
      resolution: '1h',
      duration: '14 days',
      time_coverage: { start: '2026-05-01T00:00:00Z', end: '2026-05-15T00:00:00Z', span_hours: 336 },
      missing_percentage: 0,
      duplicate_timestamps: 0,
      outlier_count: 0,
      daily_seasonality: true,
      weekly_seasonality: true,
      detected_seasonality: ['24h cycle', '7d cycle'],
      quality: { missing_values: 0, duplicates: 0, gaps: 0, constant_columns: [], parse_failures: 0, outliers: 0 },
      correlations: [{ feature: 'temp', correlation: 0.76 }],
      line_chart: [
        { timestamp: '2026-05-01T00:00:00Z', value: 45.2 },
        { timestamp: '2026-05-02T00:00:00Z', value: 50.1 },
      ],
    },
    dataset_fingerprint: 'abc1234',
    use_multivariate: true,
    covariate_provider: 'open_meteo',
    covariate_provider_config: {},
    feature_pack: 'electric_demand',
    selected_covariates: ['temperature', 'humidity', 'hour'],
    model_id: 'auto',
    metrics: ['rmse', 'mae'],
    primary_metric: 'rmse',
    advanced_config: { horizon_hours: 24, quantiles: [0.1, 0.5, 0.9] },
    latest_experiment_id: 88,
    latest_experiment: {
      id: 88,
      status: 'completed',
      results: { valid_through: new Date(Date.now() + 86400000).toISOString() },
      completed_at: '2026-05-15T12:00:00Z',
      started_at: '2026-05-15T11:58:00Z',
      valid_through: new Date(Date.now() + 86400000).toISOString(),
    },
    schedule_policy: {
      mode: 'schedule',
      firstRunAt: '2026-06-01T00:00:00Z',
      timezone: 'UTC',
      repeatEveryDays: 1,
    },
    created_at: '2026-05-01T00:00:00Z',
    updated_at: '2026-05-15T00:00:00Z',
  }

  describe('ForecastingOverview', () => {
    it('renders overview stats and task table with type badges', () => {
      render(<ForecastingOverview initialTasks={[sampleTask]} token="test-token" />)
      expect(screen.getByText('Forecasting workbench')).toBeInTheDocument()
      expect(screen.getAllByText('District Load Model').length).toBeGreaterThanOrEqual(1)
      expect(screen.getByText('Electric demand')).toBeInTheDocument()
      expect(screen.getByText('Active schedules')).toBeInTheDocument()
      expect(screen.getByText('Fresh forecasts')).toBeInTheDocument()
    })
  })

  describe('ForecastingWorkbench', () => {
    it('renders the run rail and the five playground sections', () => {
      render(<ForecastingWorkbench initialTask={sampleTask} token="test-token" />)
      expect(screen.getByText('Live run configuration')).toBeInTheDocument()
      for (const title of [
        '1. Historical data',
        '2. Data profile and test range',
        '3. Model configuration',
        '4. Optional multivariate covariates',
        '5. Result',
      ]) {
        expect(screen.getByText(title)).toBeInTheDocument()
      }
    })

    it('opens detailed analysis drawer on button click', async () => {
      render(<ForecastingWorkbench initialTask={sampleTask} token="test-token" />)
      const btn = screen.getByRole('button', { name: /detailed analysis/i })
      fireEvent.click(btn)
      await waitFor(() => {
        expect(screen.getByText('Detailed data analysis')).toBeInTheDocument()
      })
    })

    it('renames from the title and saves the name straight away', async () => {
      render(<ForecastingWorkbench initialTask={sampleTask} token="test-token" />)
      fireEvent.click(screen.getByRole('button', { name: 'Rename forecast' }))
      const input = screen.getByRole('textbox', { name: 'Forecast name' })
      fireEvent.change(input, { target: { value: 'Campus load' } })
      fireEvent.keyDown(input, { key: 'Enter' })
      expect(await screen.findByRole('heading', { name: 'Campus load' })).toBeInTheDocument()
      expect(forecastTasks.updateForecastTask).toHaveBeenCalledWith(1, { name: 'Campus load' }, 'test-token')
    })

    it('ignores an empty name', () => {
      vi.mocked(forecastTasks.updateForecastTask).mockClear()
      render(<ForecastingWorkbench initialTask={sampleTask} token="test-token" />)
      fireEvent.click(screen.getByRole('button', { name: 'Rename forecast' }))
      const input = screen.getByRole('textbox', { name: 'Forecast name' })
      fireEvent.change(input, { target: { value: '   ' } })
      fireEvent.keyDown(input, { key: 'Enter' })
      expect(screen.getByRole('heading', { name: 'District Load Model' })).toBeInTheDocument()
      expect(forecastTasks.updateForecastTask).not.toHaveBeenCalled()
    })

    it('refuses to run before a dataset has been profiled', async () => {
      render(<ForecastingWorkbench token="test-token" />)
      fireEvent.click(screen.getByRole('button', { name: /run forecast/i }))
      expect(await screen.findByText(/Profile a dataset first/)).toBeInTheDocument()
      expect(forecastTasks.createForecastTask).not.toHaveBeenCalled()
      expect(forecastTasks.runForecastTask).not.toHaveBeenCalled()
    })

    it('runs in place and lists the new run in the comparison instead of leaving the page', async () => {
      vi.mocked(forecastTasks.listForecastTaskRuns).mockResolvedValue([
        {
          experiment_id: 101, name: 'Run', status: 'completed', progress_pct: 100, created_at: '2026-05-15T12:00:00Z',
          completed_at: '2026-05-15T12:01:00Z', duration_sec: 60, error_message: null, model_id: 'auto',
          model_label: 'Automatic selection', chosen_model_id: 'seasonal_naive', fallback_reason: null,
          primary_metric: 'rmse', metrics: { mae: 4.2, rmse: 5.5 },
        },
      ])
      render(
        <ForecastingWorkbench
          initialTask={{ ...sampleTask, historical_source: { kind: 'upload' }, schedule_policy: { mode: 'run_now' } }}
          token="test-token"
        />,
      )
      fireEvent.click(screen.getByRole('button', { name: /run forecast/i }))
      await waitFor(() => expect(forecastTasks.runForecastTask).toHaveBeenCalledWith(99, 'test-token'))
      expect(forecastTasks.updateForecastTask).toHaveBeenCalledWith(
        1,
        // Every run reports all four metrics; the test range (none profiled here) travels with the config.
        expect.objectContaining({
          modelId: 'auto',
          metrics: ['mae', 'rmse', 'smape', 'wql'],
          advancedConfig: expect.objectContaining({ test_start: null, test_end: null }),
        }),
        'test-token',
      )
      // A workspace dataset sends no date range: the backend treats a changed range as new data and drops the profile.
      expect(vi.mocked(forecastTasks.updateForecastTask).mock.lastCall?.[1]).not.toHaveProperty('startDate')
      // The new run is the latest-run card, with its metrics and a link to its full result.
      expect(await screen.findByRole('link', { name: /open full result/i })).toHaveAttribute('href', '/forecasting/99/result/101')
      expect(push).not.toHaveBeenCalled()
    })
  })
})

describe('useForecastWorkbench column mapping', () => {
  it('re-maps the target from the dataset header when the forecast type changes', async () => {
    vi.mocked(getDatasets).mockResolvedValueOnce([
      {
        id: 1,
        name: 'Demand',
        category: 'DEMAND',
        metadata_: { columns: ['DateTime', 'Nominatie [kWh]', 'Realisatie [kWh]', 'pv_yield_kw'] },
      },
    ] as unknown as Awaited<ReturnType<typeof getDatasets>>)
    const task = { id: 5, name: 'Demand', forecast_type: 'electric_demand', dataset_id: 1, target_column: null, timestamp_column: null } as unknown as ForecastTask
    const { result } = renderHook(() =>
      useForecastWorkbench(task, 'test-token', { name: { current: null }, target: { current: null } }),
    )
    await waitFor(() => expect(result.current.datasetColumns).not.toBeNull())
    expect(result.current.timestampColumn).toBe('DateTime')
    expect(result.current.targetColumn).toBe('Realisatie [kWh]')

    act(() => result.current.handleTypeChange('pv_generation'))
    expect(result.current.targetColumn).toBe('pv_yield_kw')

    // No price column in a demand file: the target is left for the user, never a free-text default.
    act(() => result.current.handleTypeChange('market_price'))
    expect(result.current.targetColumn).toBe('')
  })
})
