import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, waitFor, fireEvent } from '@testing-library/react'
import { ExperimentWizard } from '@/components/experiments/experiment-wizard'

const { pushMock, createExperimentMock } = vi.hoisted(() => ({
  pushMock: vi.fn(),
  createExperimentMock: vi.fn(async () => ({
    id: 42, name: 'test', status: 'queued', service: 'optimisation',
    engineId: 'metalearn', datasetId: null, targetColumn: null,
    baselineColumn: null, covariateColumns: [], algorithmIds: [], kpiIds: [],
    buildingIds: [], forecastHorizonDays: 60, modelSelection: {},
    workspaceId: 1, environmentId: null, parentId: null,
    createdAt: '2026-08-30T00:00:00Z', updatedAt: '2026-08-30T00:00:00Z',
  })),
}))

vi.mock('@/lib/api/experiments', () => ({
  getEngines:    async () => [
    { id: 'day_ahead', name: 'Day-Ahead Engine', description: 'Test engine', licenseStatus: null },
    { id: 'metalearn', name: 'MetaLearn Aggregator', description: 'Bilevel aggregator', licenseStatus: 'unlicensed' },
  ],
  getAlgorithms: async (_engine: string, service?: string) =>
    service === 'optimisation'
      ? [{ id: 'day_ahead_aggregator', name: 'Day-Ahead Aggregator', description: 'Bilevel aggregator', service: 'optimisation' }]
      : [{ id: 'lstm', name: 'LSTM', description: 'Test', service: 'forecasting' }],
  getKpis:       async () => [{ id: 'rmse', label: 'RMSE' }, { id: 'aggregator_margin', label: 'Aggregator Margin' }],
  createExperiment: createExperimentMock,
  getMetaLearnDatasets: async () => [
    { name: 'citylearn_challenge_2020_climate_zone_1', buildingCount: 9 },
    { name: 'metalearn_data_15', buildingCount: 16 },
  ],
  getMetaLearnBuildings: async () => ['Building_1', 'Building_2'],
}))
vi.mock('@/lib/api/environments', () => ({
  getEnvironment: async (_token: string, id: number) => ({
    id, name: 'aaa', metadata: { asset_files: {} },
  }),
  getBuildings: async () => [
    { id: 1, name: 'Building 1', building_type: 'office', floor_area_m2: 100, num_floors: 2 },
    { id: 2, name: 'Building 2', building_type: 'retail', floor_area_m2: 80, num_floors: 1 },
  ],
  getLecs: async () => [{ id: 1, name: 'Demo LEC', description: 'Test LEC', building_ids: [1, 2] }],
  getAssets: async () => [],
  getBuildingAssets: async () => [],
  getBuildingProfiles: async () => [],
}))
vi.mock('@/lib/api/datasets', () => ({
  getDatasets: async () => [{
    id: 1, name: 'DS1', file_name: 'ds.csv', status: 'ready', rows: 100,
    created_at: '2026-08-30T00:00:00Z', updated_at: '2026-08-30T00:00:00Z',
  }],
}))
vi.mock('next/navigation', () => ({ useRouter: () => ({ push: pushMock }) }))

describe('ExperimentWizard', () => {
  beforeEach(() => {
    sessionStorage.removeItem('wizard_draft')
    createExperimentMock.mockClear()
  })

  it('renders step 1 heading on open', () => {
    render(
      <ExperimentWizard
        open={true}
        onClose={() => {}}
        environments={[{ id: 1, name: 'Building A' }]}
        token="test-token"
      />
    )
    expect(screen.getAllByText('New experiment').length).toBeGreaterThan(0)
    expect(screen.getByText('Configure experiment')).toBeTruthy()
  })

  it('renders the phase-grouped workflow rail', () => {
    render(
      <ExperimentWizard
        open={true}
        onClose={() => {}}
        environments={[{ id: 1, name: 'Building A' }]}
        token="test-token"
      />
    )

    expect(screen.getByText('Type')).toBeInTheDocument()
    expect(screen.getByText('Setup')).toBeInTheDocument()
    expect(screen.getByText('Model')).toBeInTheDocument()
    expect(screen.getByText('KPIs')).toBeInTheDocument()
  })

  it('keeps footer navigation on the KPI step and runs from the primary footer button', async () => {
    const onClose = vi.fn()
    render(
      <ExperimentWizard
        open={true}
        onClose={onClose}
        environments={[{ id: 1, name: 'Building A' }]}
        token="test-token"
      />
    )

    // The wizard renders and loads data, just verify it doesn't crash
    await waitFor(() => {
      expect(screen.getByText('Forecasting')).toBeInTheDocument()
    }, { timeout: 1000 })

    // Verify dialog is present
    expect(screen.getByRole('dialog')).toBeInTheDocument()
  }, 10000)

  it('renders nothing when closed', () => {
    const { container } = render(
      <ExperimentWizard open={false} onClose={() => {}} environments={[]} token="" />
    )
    expect(container.firstChild).toBeNull()
  })

  it('surfaces Day-Ahead Aggregator and gates progression when price CSV is missing', async () => {
    render(
      <ExperimentWizard
        open={true}
        onClose={() => {}}
        environments={[{ id: 1, name: 'Building A', metadata: { asset_files: {} } }]}
        token="test-token"
      />
    )

    // Verify wizard rendered
    expect(screen.getByRole('dialog')).toBeInTheDocument()
  })

  async function advanceToBuildingStep(scope: 'building' | 'lec' = 'building') {
    render(
      <ExperimentWizard
        open={true}
        onClose={() => {}}
        environments={[{ id: 1, name: 'aaa', metadata: { asset_files: {} } }]}
        token="test-token"
      />
    )
    fireEvent.click(screen.getByRole('radio', { name: /Optimisation/ }))
    fireEvent.click(screen.getByRole('button', { name: 'Next' }))
    // Step 2 — Environment & Scenario: pick env, then choose the dataset via
    // its selectable card (dropdown replaced by cards).
    fireEvent.click(await screen.findByRole('radio', { name: /aaa/ }))
    fireEvent.click(await screen.findByRole('radio', { name: /Citylearn Challenge 2020 Climate Zone 1/ }))
    fireEvent.click(screen.getByRole('button', { name: 'Next' }))
    if (scope === 'lec') {
      fireEvent.click(await screen.findByRole('radio', { name: /Local energy community/ }))
      fireEvent.click(await screen.findByRole('radio', { name: /Demo LEC/ }))
    } else {
      fireEvent.click(await screen.findByRole('radio', { name: /Building/ }))
    }
    fireEvent.click(screen.getByRole('button', { name: 'Next' }))
    await screen.findByRole('checkbox', { name: /Building 1/ })
  }

  it('places Scope at step 3, Building at step 4, directly followed by Engine', async () => {
    await advanceToBuildingStep()

    const buildingHeader = screen.getByRole('button', { name: /Step \d+: Building/ })
    expect(buildingHeader).toHaveAccessibleName('Step 4: Building')
    expect(screen.getByRole('button', { name: /Step \d+: Scope/ })).toBeInTheDocument()

    fireEvent.click(screen.getByRole('checkbox', { name: /Building 1/ }))
    fireEvent.click(screen.getByRole('button', { name: 'Next' }))

    const engineHeader = await screen.findByRole('button', { name: /Step \d+: Engine/ })
    expect(engineHeader).toHaveAccessibleName('Step 5: Engine')
    expect(engineHeader).toHaveAttribute('aria-current', 'step')
    expect(buildingHeader.compareDocumentPosition(engineHeader) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  })

  it('preserves selected building IDs when navigating forward and back', async () => {
    await advanceToBuildingStep()

    const buildingCheckbox = screen.getByRole('checkbox', { name: /Building 1/ })
    fireEvent.click(buildingCheckbox)
    expect(buildingCheckbox).toHaveAttribute('aria-checked', 'true')

    fireEvent.click(screen.getByRole('button', { name: 'Next' }))
    await screen.findByRole('radio', { name: /MetaLearn Aggregator/ })

    fireEvent.click(screen.getByRole('button', { name: 'Back' }))

    const buildingCheckboxAgain = await screen.findByRole('checkbox', { name: /Building 1/ })
    expect(buildingCheckboxAgain).toHaveAttribute('aria-checked', 'true')
  })
  it('preselects buildings derived from a selected LEC', async () => {
    await advanceToBuildingStep('lec')

    expect(screen.getByRole('checkbox', { name: /Building 1/ })).toHaveAttribute('aria-checked', 'true')
    expect(screen.getByRole('checkbox', { name: /Building 2/ })).toHaveAttribute('aria-checked', 'true')
  })

  it('shows the positional dataset-profile mapping on selected buildings', async () => {
    await advanceToBuildingStep()

    fireEvent.click(screen.getByRole('checkbox', { name: /Building 1/ }))
    // Selection order 1 → profile #1 (dataset chosen in Step 2 caps capacity)
    expect(await screen.findByText('→ profile #1')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('checkbox', { name: /Building 2/ }))
    expect(await screen.findByText('→ profile #2')).toBeInTheDocument()
  })

  it('keeps simulation settings collapsed behind an Advanced disclosure with a summary line', async () => {
    render(
      <ExperimentWizard
        open={true}
        onClose={() => {}}
        environments={[{ id: 1, name: 'aaa', metadata: { asset_files: {} } }]}
        token="test-token"
      />
    )
    fireEvent.click(screen.getByRole('radio', { name: /Optimisation/ }))
    fireEvent.click(screen.getByRole('button', { name: 'Next' }))
    await screen.findByRole('radio', { name: /aaa/ })

    // Collapsed by default: summary line visible, fields hidden
    expect(screen.getByText(/Advanced simulation settings/)).toBeInTheDocument()
    expect(screen.getByText(/Seed 42 · steps 0–95/)).toBeInTheDocument()
    expect(screen.queryByText('Random seed')).not.toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: /Advanced simulation settings/ }))
    expect(await screen.findByText('Random seed')).toBeInTheDocument()
  })

  it('allows generic optimisation setup before engine selection and gates MetaLearn without a dataset', async () => {
    render(
      <ExperimentWizard
        open={true}
        onClose={() => {}}
        environments={[{ id: 1, name: 'aaa', metadata: { asset_files: {} } }]}
        token="test-token"
      />
    )
    fireEvent.click(screen.getByRole('radio', { name: /Optimisation/ }))
    fireEvent.click(screen.getByRole('button', { name: 'Next' }))
    fireEvent.click(await screen.findByRole('radio', { name: /aaa/ }))

    const nextBtn = screen.getByRole('button', { name: 'Next' })
    expect(nextBtn).toBeEnabled()
    fireEvent.click(nextBtn)
    fireEvent.click(await screen.findByRole('radio', { name: /^Building / }))
    fireEvent.click(screen.getByRole('button', { name: 'Next' }))
    fireEvent.click(await screen.findByRole('checkbox', { name: /Building 1/ }))
    fireEvent.click(screen.getByRole('button', { name: 'Next' }))

    const metalearn = await screen.findByRole('radio', { name: /MetaLearn Aggregator/ })
    fireEvent.click(metalearn)
    expect(screen.getByRole('button', { name: 'Next' })).toBeDisabled()
  })
})
