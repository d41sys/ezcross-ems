import { act, renderHook, waitFor } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import type * as forecastTasks from '@/lib/api/forecast-tasks'
import type { ForecastTaskUpdatePayload } from '@/lib/api/forecast-tasks'
import { modelCatalog, forecastTasks as taskFixtures } from '@/components/forecasting/__fixtures__/forecasting'
import { useForecastWorkbench } from '@/components/forecasting/use-forecast-workbench'

const { TIDE_INPUTS, runForecastTask, updateForecastTask, datasetColumns } = vi.hoisted(() => ({
  TIDE_INPUTS: ['temperature_2m', 'sunshine_duration', 'shortwave_radiation', 'relative_humidity_2m', 'precipitation', 'cloud_cover'],
  runForecastTask: vi.fn(async () => ({ experiment_id: 1, status: 'queued' })),
  updateForecastTask: vi.fn(async (_id: number, _payload: ForecastTaskUpdatePayload) => ({ id: 7 })),
  datasetColumns: { current: [] as string[] },
}))

vi.mock('@/lib/api/forecast-tasks', async () => {
  const actual = await vi.importActual<typeof forecastTasks>('@/lib/api/forecast-tasks')
  return {
    ...actual,
    getForecastModelCatalog: vi.fn(async () => modelCatalog),
    listForecastTaskRuns: vi.fn().mockResolvedValue([]),
    updateForecastTask: (id: number, payload: ForecastTaskUpdatePayload) => updateForecastTask(id, payload),
    runForecastTask: () => runForecastTask(),
  }
})

vi.mock('@/lib/api/datasets', () => ({
  // Header of the one workspace dataset; each test sets which of TiDE's trained inputs it carries.
  getDatasets: vi.fn(async () => [{ id: 26, name: 'Innova load + weather', category: 'DEMAND', metadata_: { columns: datasetColumns.current } }]),
  getDataset: vi.fn(),
}))

vi.mock('@/lib/api/experiments', () => ({ deleteExperiment: vi.fn() }))

const refs = { name: { current: null }, target: { current: null }, data: { current: null } }

function renderWorkbench(columns: string[] = TIDE_INPUTS.slice(0, 5)) {
  datasetColumns.current = ['DateTime', 'Realisatie [kWh]', ...columns, 'hour']
  const base = taskFixtures[0]
  // The profile's numeric columns are what "In file" offers; they match the dataset header here.
  const profile = base.eda_profile ? { ...base.eda_profile, numeric_columns: datasetColumns.current.slice(1) } : null
  const task = { ...base, eda_profile: profile, schedule_policy: { mode: 'run_now' as const }, id: 7, dataset_id: 26, target_column: 'Realisatie [kWh]', timestamp_column: 'DateTime', model_id: 'auto', use_multivariate: false, covariate_provider: 'open_meteo', selected_covariates: ['hour'] }
  return renderHook(() => useForecastWorkbench(task, 'token', refs))
}

describe('useForecastWorkbench with a pretrained model', () => {
  it('recommends the trained inputs the dataset has when TiDE is chosen and drops them when it is left', async () => {
    const { result } = renderWorkbench()
    await waitFor(() => expect(result.current.catalog).not.toBeNull())
    await waitFor(() => expect(result.current.datasetColumns).not.toBeNull())

    act(() => result.current.setSelectedModel('tide'))
    expect(result.current.useMultivariate).toBe(true)
    // Its inputs are dataset columns, so the provider moves to "In file" and lists them.
    expect(result.current.covariateProvider).toBe('in_file')
    expect(result.current.fileColumns).toEqual([...TIDE_INPUTS.slice(0, 5), 'hour'])
    // User picks are kept; only columns present in the dataset are picked (cloud_cover is not).
    expect(result.current.selectedCovariates).toEqual(['hour', ...TIDE_INPUTS.slice(0, 5)])

    act(() => result.current.setSelectedModel('quantile_gbm'))
    expect(result.current.selectedCovariates).toEqual(['hour'])
  })

  it('does not run TiDE on a dataset that lacks a trained input, and names it', async () => {
    const { result } = renderWorkbench()
    await waitFor(() => expect(result.current.catalog).not.toBeNull())
    await waitFor(() => expect(result.current.datasetColumns).not.toBeNull())
    act(() => result.current.setSelectedModel('tide'))

    await act(() => result.current.handlePrimarySubmit())

    expect(runForecastTask).not.toHaveBeenCalled()
    expect(result.current.formError).toMatch(/cloud_cover, which the selected dataset does not have/)
  })

  it('does not run TiDE while a trained input is unticked, and asks to select it', async () => {
    const { result } = renderWorkbench(TIDE_INPUTS)
    await waitFor(() => expect(result.current.catalog).not.toBeNull())
    await waitFor(() => expect(result.current.datasetColumns).not.toBeNull())
    act(() => result.current.setSelectedModel('tide'))
    act(() => result.current.setSelectedCovariates(result.current.selectedCovariates.filter((c) => c !== 'precipitation')))

    await act(() => result.current.handlePrimarySubmit())

    expect(runForecastTask).not.toHaveBeenCalled()
    expect(result.current.formError).toMatch(/Select precipitation under Optional multivariate covariates/)
  })
})

describe('useForecastWorkbench run payload', () => {
  it('keeps an "In file" column named like a crawled weather feature (cloud_cover)', async () => {
    const { result } = renderWorkbench(TIDE_INPUTS)
    await waitFor(() => expect(result.current.catalog).not.toBeNull())
    await waitFor(() => expect(result.current.datasetColumns).not.toBeNull())
    act(() => result.current.setSelectedModel('tide'))

    await act(() => result.current.handlePrimarySubmit())

    expect(result.current.formError).toBeNull()
    expect(updateForecastTask.mock.calls.at(-1)?.[1].selectedCovariates).toEqual(expect.arrayContaining(TIDE_INPUTS))
    expect(runForecastTask).toHaveBeenCalled()
  })
})

describe('useForecastWorkbench batch', () => {
  it('runs each saved configuration with its own settings, in order, and lists the run ID of each', async () => {
    const { result } = renderWorkbench(TIDE_INPUTS)
    await waitFor(() => expect(result.current.catalog).not.toBeNull())
    await waitFor(() => expect(result.current.datasetColumns).not.toBeNull())
    act(() => result.current.setSelectedModel('tide'))
    act(() => result.current.addToBatch())
    act(() => result.current.setHorizonHours(48))
    act(() => result.current.addToBatch())
    expect(result.current.batch).toHaveLength(2)
    updateForecastTask.mockClear()
    runForecastTask.mockClear()

    await act(() => result.current.handlePrimarySubmit())

    expect(updateForecastTask.mock.calls.map(([, payload]) => payload.advancedConfig?.horizon_hours)).toEqual([24, 48])
    expect(runForecastTask).toHaveBeenCalledTimes(2)
    expect(result.current.batch.map((entry) => entry.runId)).toEqual([1, 1])
    // The next configuration starts a new batch; the ran one is not run again.
    act(() => result.current.addToBatch())
    expect(result.current.batch.map((entry) => entry.runId)).toEqual([null])
  })
})
