import { beforeEach, describe, expect, it, vi } from 'vitest'

const apiFetchMock = vi.hoisted(() => vi.fn())

vi.mock('@/lib/api/core', () => ({
  apiFetch: apiFetchMock,
  apiFetchBlob: vi.fn(),
}))

import { getExperiment } from '@/lib/api/experiments'

describe('experiment API mapping', () => {
  beforeEach(() => {
    apiFetchMock.mockReset()
  })

  it('preserves the forecast task relation for forecast run routes', async () => {
    apiFetchMock.mockResolvedValue({
      id: 88,
      name: 'Forecast run',
      workspace_id: 1,
      environment_id: null,
      engine_id: 'ezcross',
      service: 'forecasting',
      dataset_id: 5,
      target_column: 'load_kw',
      baseline_column: null,
      covariate_columns: [],
      time_series_inputs: [],
      target_role: 'electric_demand',
      algorithm_ids: ['seasonal_naive'],
      kpi_ids: ['mae'],
      building_ids: [],
      forecast_horizon_days: 1,
      forecast_horizon_steps: 24,
      validation_window_days: 1,
      model_selection: {},
      weather_source: null,
      forecast_source_experiment_id: null,
      forecast_task_id: 12,
      metalearn_config: null,
      status: 'completed',
      progress_pct: 100,
      logs: [],
      results: null,
      error_message: null,
      task_id: null,
      created_at: '2026-09-12T00:00:00Z',
      started_at: '2026-09-12T00:00:00Z',
      completed_at: '2026-09-12T00:01:00Z',
      duration_sec: 60,
      optimization_scope: null,
      lec_id: null,
    })

    const experiment = await getExperiment(88, 'token')

    expect(experiment.forecastTaskId).toBe(12)
  })
})
