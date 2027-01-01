import { describe, it, expect, vi, beforeEach } from 'vitest'
import {
  getExperiments,
  getExperiment,
  getEngines,
  getAlgorithms,
  getKpis,
  createExperiment,
} from '@/lib/api/experiments'

const TOKEN = 'test-token'
const _WORKSPACE_ID = 1

// Mock apiFetch so tests don't make real HTTP calls
vi.mock('@/lib/api/core', () => ({
  apiFetch: vi.fn(),
  ApiError: class ApiError extends Error {
    constructor(public status: number, public body: unknown) {
      super(`API error ${status}`)
    }
  },
}))

import { apiFetch } from '@/lib/api/core'
const mockApiFetch = vi.mocked(apiFetch)

beforeEach(() => {
  vi.clearAllMocks()
})

describe('experiments API', () => {
  it('getExperiments maps response array', async () => {
    mockApiFetch.mockResolvedValueOnce([
      {
        id: 1, name: 'Test', workspace_id: 1, environment_id: 1,
        engine_id: 'pypsa', service: 'forecasting', dataset_id: 1,
        target_column: 'load_kw', covariate_columns: ['temperature_c'],
        algorithm_ids: ['lstm'], kpi_ids: ['rmse'], status: 'completed',
        progress_pct: 100, logs: [], results: null, error_message: null,
        task_id: null, created_at: '2026-01-01T00:00:00Z', started_at: null,
        completed_at: null, duration_sec: null,
      },
    ])
    const result = await getExperiments(TOKEN)
    expect(Array.isArray(result)).toBe(true)
    expect(result.length).toBe(1)
    expect(result[0].id).toBe(1)
  })

  it('getExperiment maps single response', async () => {
    mockApiFetch.mockResolvedValueOnce({
      id: 2, name: 'Single', workspace_id: 1, environment_id: 2,
      engine_id: 'opendss', service: 'optimisation', dataset_id: 2,
      target_column: null, covariate_columns: [],
      algorithm_ids: ['mpc'], kpi_ids: ['cost_saving', 'self_suff', 'self_sufficiency_pct'], status: 'running',
      progress_pct: 50, logs: [], error_message: null,
      results: {
        metrics: { cost_saving: 300, self_suff: 40 },
        perAlgorithm: {
          mpc: { status: 'optimal', kpis: { cost_saving: 300, self_suff: 40 } },
          lp: { status: 'error', error: 'infeasible' },
        },
      },
      task_id: null, created_at: '2026-01-01T00:00:00Z', started_at: null,
      completed_at: null, duration_sec: null,
    })
    const result = await getExperiment(2, TOKEN)
    expect(result.id).toBe(2)
    expect(result.progressPct).toBe(50)
    // An older run stored its cost as a saving, and its KPIs under short names.
    expect(result.kpiIds).toEqual(['self_sufficiency_pct'])
    expect(result.results?.metrics).toEqual({ self_sufficiency_pct: 40 })
    expect(result.results?.perAlgorithm?.mpc.kpis).toEqual({ self_sufficiency_pct: 40 })
    expect(result.results?.perAlgorithm?.lp).toMatchObject({ status: 'error', error: 'infeasible' })
  })

  it('getEngines maps response', async () => {
    mockApiFetch.mockResolvedValueOnce([
      { id: 'pypsa', name: 'PyPSA', description: 'Power system analysis' },
    ])
    const engines = await getEngines(TOKEN)
    expect(engines.length).toBeGreaterThan(0)
    expect(engines[0]).toHaveProperty('id')
    expect(engines[0]).toHaveProperty('name')
    expect(engines[0]).toHaveProperty('description')
  })

  it('getAlgorithms maps filtered response', async () => {
    mockApiFetch.mockResolvedValueOnce([
      { id: 'lstm', name: 'LSTM', description: 'Neural net', service: 'forecasting' },
    ])
    const algs = await getAlgorithms('pypsa', 'forecasting', TOKEN)
    algs.forEach(a => expect(a.service).toBe('forecasting'))
  })

  it('getKpis returns labelled kpis for service (static)', async () => {
    const kpis = await getKpis('forecasting')
    expect(kpis.length).toBeGreaterThanOrEqual(5)
    expect(kpis.some(k => k.id === 'rmse')).toBe(true)
    expect(kpis.some(k => k.id === 'mae')).toBe(true)
    expect(kpis.some(k => k.id === 'mape')).toBe(true)
    expect(kpis.some(k => k.id === 'r2')).toBe(true)
    expect(kpis.some(k => k.id === 'smape')).toBe(true)
    expect(kpis[0]).toHaveProperty('id')
    expect(kpis[0]).toHaveProperty('label')
  })

  it('createExperiment returns mapped experiment', async () => {
    mockApiFetch.mockResolvedValueOnce({
      id: 99, name: 'Test', workspace_id: 1, environment_id: 1,
      engine_id: 'pypsa', service: 'forecasting', dataset_id: 1,
      target_column: 'load_kw', covariate_columns: ['temperature_c'],
      algorithm_ids: ['lstm'], kpi_ids: ['rmse'], status: 'queued',
      progress_pct: 0, logs: [], results: null, error_message: null,
      task_id: null, created_at: '2026-01-01T00:00:00Z', started_at: null,
      completed_at: null, duration_sec: null,
    })
    const exp = await createExperiment(
      {
        name: 'Test', environmentId: 1, engineId: 'pypsa',
        service: 'forecasting', datasetId: 1, targetColumn: 'load_kw',
        covariateColumns: ['temperature_c'], algorithmIds: ['lstm'], kpiIds: ['rmse'],
      },
      TOKEN,
    )
    expect(exp.id).toBe(99)
    expect(exp.status).toBe('queued')
  })
})
