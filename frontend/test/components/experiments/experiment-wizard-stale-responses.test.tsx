import { describe, it, expect, vi, beforeEach } from 'vitest'
import { act, render, screen, fireEvent } from '@testing-library/react'
import { ExperimentWizard } from '@/components/experiments/experiment-wizard'

// Each wizard effect fetches data for the *current* selection. When the user
// changes the selection before the previous request settles, the late
// response for the old selection must be discarded instead of overwriting the
// data for the new one.

type Deferred<T> = PromiseWithResolvers<T>

const pending = vi.hoisted(() => ({
  algorithms: new Map<string, Deferred<unknown>>(),
  kpis: new Map<string, Deferred<unknown>>(),
  models: new Map<number, Deferred<unknown>>(),
}))

function pendingFor<K, T>(map: Map<K, Deferred<unknown>>, key: K): Promise<T> {
  const d = Promise.withResolvers<unknown>()
  map.set(key, d)
  return d.promise as Promise<T>
}

vi.mock('@/lib/api/experiments', () => ({
  getEngines: async () => [
    { id: 'alpha', name: 'Alpha Engine', description: 'A', licenseStatus: null },
    { id: 'beta', name: 'Beta Engine', description: 'B', licenseStatus: null },
  ],
  getAlgorithms: (engine: string) => pendingFor(pending.algorithms, engine),
  getKpis: (service: string) => pendingFor(pending.kpis, service),
  createExperiment: async () => ({}),
  getMetaLearnDatasets: async () => [],
  getMetaLearnBuildings: async () => [],
}))
vi.mock('@/lib/api/environments', () => ({
  getEnvironment: async (_token: string, id: number) => ({ id, name: 'aaa', metadata: { asset_files: {} } }),
  getBuildings: async () => [
    { id: 1, name: 'Building 1', building_type: 'office', floor_area_m2: 100, num_floors: 2 },
  ],
  getLecs: async () => [],
  getAssets: async () => [],
  getBuildingAssets: async () => [],
  getBuildingProfiles: async () => [],
}))
vi.mock('@/lib/api/datasets', () => ({
  getDatasets: async () => [15, 60].map((minutes) => ({
    id: minutes, name: `DS${minutes}`, description: null, file_type: 'csv', category: 'demand',
    file_size_bytes: 1, row_count: 100, tags: [], uploaded_by: 1,
    metadata_: { columns: ['timestamp', 'load_kw'], resolution_minutes: minutes },
    created_at: '2026-08-30T00:00:00Z', updated_at: '2026-08-30T00:00:00Z',
  })),
}))
vi.mock('@/lib/api/models', () => ({
  getForecastModels: (_token: string, filters: { resolutionMinutes?: number } = {}) =>
    filters.resolutionMinutes === undefined
      ? Promise.resolve([])
      : pendingFor(pending.models, filters.resolutionMinutes),
}))
vi.mock('next/navigation', () => ({ useRouter: () => ({ push: vi.fn() }) }))

const algo = (id: string, name: string, service: string) => ({ id, name, description: name, service })

async function settle(map: Map<string | number, Deferred<unknown>>, key: string | number, value: unknown) {
  await act(async () => { map.get(key)!.resolve(value) })
}

function renderWizard() {
  render(
    <ExperimentWizard
      open
      onClose={() => {}}
      environments={[{ id: 1, name: 'aaa', metadata: { asset_files: {} } }]}
      token="test-token"
    />,
  )
}

function seedDraft(draft: Record<string, unknown>) {
  sessionStorage.setItem('wizard_draft', JSON.stringify({
    step: 1, name: '', service: null, environmentId: null, scope: null, lecId: null,
    buildingIds: [], engineId: null, datasetId: null, targetColumn: null, baselineColumn: null,
    covariateColumns: [], forecastHorizonDays: 60, forecastHorizonSteps: null,
    validationWindowDays: 60, algorithmIds: [], kpiIds: [], modelSelection: {},
    weatherSource: 'off',
    metalearn: {
      datasetName: null, buildings: [], profileMap: {}, randomSeed: 42,
      simulationStartTimeStep: 0, simulationEndTimeStep: 95, episodeTimeSteps: 96, secondsPerTimeStep: 900,
    },
    scopeDerivedBuildings: false,
    ...draft,
  }))
}

describe('ExperimentWizard discards late responses for a superseded selection', () => {
  beforeEach(() => {
    sessionStorage.removeItem('wizard_draft')
    pending.algorithms.clear()
    pending.kpis.clear()
    pending.models.clear()
  })

  it('lists the algorithms of the engine picked last, not the slower earlier engine', async () => {
    seedDraft({ step: 3, service: 'forecasting', datasetId: 15, targetColumn: 'load_kw' })
    renderWizard()

    fireEvent.click(await screen.findByRole('radio', { name: /Alpha Engine/ }))
    fireEvent.click(screen.getByRole('radio', { name: /Beta Engine/ }))
    await settle(pending.algorithms, 'beta', [algo('beta_algo', 'Beta Algo', 'forecasting')])
    await settle(pending.algorithms, 'alpha', [algo('alpha_algo', 'Alpha Algo', 'forecasting')])

    fireEvent.click(screen.getByRole('button', { name: 'Next' }))
    expect(await screen.findByRole('checkbox', { name: /Beta Algo/ })).toBeInTheDocument()
    expect(screen.queryByRole('checkbox', { name: /Alpha Algo/ })).not.toBeInTheDocument()
  })

  it('offers the KPIs of the service picked last, not the slower earlier service', async () => {
    renderWizard()

    fireEvent.click(screen.getByRole('radio', { name: /Forecasting/ }))
    fireEvent.click(screen.getByRole('radio', { name: /Optimisation/ }))
    await settle(pending.kpis, 'optimisation', [{ id: 'aggregator_margin', label: 'Aggregator Margin' }])
    await settle(pending.kpis, 'forecasting', [{ id: 'rmse', label: 'RMSE' }])

    // optimisation: service → environment → scope → building → engine → algorithms → kpis
    fireEvent.click(screen.getByRole('button', { name: 'Next' }))
    fireEvent.click(await screen.findByRole('radio', { name: /aaa/ }))
    fireEvent.click(screen.getByRole('button', { name: 'Next' }))
    fireEvent.click(await screen.findByRole('radio', { name: /^Building / }))
    fireEvent.click(screen.getByRole('button', { name: 'Next' }))
    fireEvent.click(await screen.findByRole('checkbox', { name: /Building 1/ }))
    fireEvent.click(screen.getByRole('button', { name: 'Next' }))
    fireEvent.click(await screen.findByRole('radio', { name: /Alpha Engine/ }))
    await settle(pending.algorithms, 'alpha', [])
    fireEvent.click(screen.getByRole('button', { name: 'Next' }))
    fireEvent.click(await screen.findByRole('checkbox', { name: /Day-Ahead Aggregator/ }))
    fireEvent.click(screen.getByRole('button', { name: 'Next' }))

    expect(await screen.findByRole('checkbox', { name: /Aggregator Margin/ })).toBeInTheDocument()
    expect(screen.queryByRole('checkbox', { name: /RMSE/ })).not.toBeInTheDocument()
  })

  it('shows pre-trained models compatible with the dataset picked last, not the slower earlier dataset', async () => {
    seedDraft({ step: 2, service: 'forecasting', engineId: 'alpha' })
    renderWizard()
    await settle(pending.algorithms, 'alpha', [algo('lstm', 'LSTM', 'forecasting')])

    fireEvent.click(await screen.findByRole('radio', { name: /Load forecasting/ }))
    fireEvent.click(await screen.findByRole('radio', { name: /DS15/ }))
    fireEvent.click(screen.getByRole('radio', { name: /DS60/ }))
    // Only the 15-minute dataset has a compatible pre-trained LSTM.
    await settle(pending.models, 60, [])
    await settle(pending.models, 15, [{
      modelId: 'innova-lstm-load-v1', modelName: 'LSTM', modelVersion: 1, algorithmId: 'lstm',
      targetRole: 'load', resolutionMinutes: 15, horizonSteps: 96, createdAt: '2026-08-30T00:00:00Z',
      artifactSha256: 'x', featureColumns: [], compatibleEngineVersion: null,
    }])

    fireEvent.click(screen.getByRole('button', { name: 'Next' }))
    fireEvent.click(screen.getByRole('button', { name: 'Next' }))
    expect(await screen.findByRole('checkbox', { name: /LSTM/ })).toBeInTheDocument()
    expect(screen.queryByText('Pre-trained compatible')).not.toBeInTheDocument()
  })
})
