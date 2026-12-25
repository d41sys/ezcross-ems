import { fireEvent, render, screen, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { EnvironmentVisualizationClient } from '@/components/charts/environment-visualization-client'
import { HeaderStateProvider } from '@/components/layout/header-state'
import {
  createEnvironmentRun,
  getEnvironment,
  getEnvironmentRun,
  getRunBatteryFlows,
  getScenarios,
  listEnvironmentRuns,
  type Environment,
  type EnvironmentRun,
} from '@/lib/api'
import type * as ApiModule from '@/lib/api'
import type { TroefSeries } from '@/lib/visualization-utils'

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
}))

vi.mock('next-auth/react', () => ({
  useSession: () => ({ data: { user: { accessToken: 'token' } }, status: 'authenticated' }),
}))

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof ApiModule>()),
  getEnvironment: vi.fn(),
  getScenarios: vi.fn(),
  listEnvironmentRuns: vi.fn(),
  createEnvironmentRun: vi.fn(),
  getEnvironmentRun: vi.fn(),
  getRunBatteryFlows: vi.fn(),
}))

const environment: Environment = {
  id: 3,
  name: 'Eindhoven campus',
  description: null,
  environment_type: 'BUILDING',
  status: 'PUBLISHED',
  country: 'NL',
  latitude: null,
  longitude: null,
  // Stored rows are normalised on read; only the fields this view shows are given.
  metadata: { simulation_rows: [{ id: 'row-1', description: 'Baseline' }] } as Environment['metadata'],
  created_at: '2026-04-22T10:00:00.000Z',
  updated_at: '2026-04-22T10:00:00.000Z',
}

const twoScenarioEnvironment: Environment = {
  ...environment,
  metadata: {
    simulation_rows: [
      { id: 'row-1', description: 'Baseline', batteryScale: '1', batteryCapacity: '15' },
      { id: 'row-2', description: 'High BESS', batteryScale: '2', batteryCapacity: '15' },
    ],
  } as Environment['metadata'],
}

function makeTroefSeries() {
  return {
    demand: [10, 12, 11, 9],
    pv: [0, 4, 8, 2],
    grid_import: [10, 8, 3, 7],
    grid_export: [0, 0, 0, 0],
    battery_charge: [0, 0, 2, 0],
    battery_discharge: [0, 0, 0, 1],
    soc: [0.5, 0.5, 0.6, 0.55],
    net_load: [10, 8, 3, 7],
  }
}

function run(status: EnvironmentRun['status']): EnvironmentRun {
  return {
    id: 41,
    environment_id: 3,
    status,
    algorithm: 'troef_milp',
    selected_simulation_ids: ['row-1'],
    input_metadata_snapshot: {},
    result_summary: null,
    error_message: null,
    celery_task_id: 'task-41',
    started_at: null,
    completed_at: null,
    created_at: '2026-04-22T10:00:00.000Z',
    updated_at: '2026-04-22T10:00:00.000Z',
  }
}

function completedTwoScenarioRun(): EnvironmentRun {
  return {
    ...run('COMPLETED'),
    id: 52,
    selected_simulation_ids: ['row-1', 'row-2'],
    input_metadata_snapshot: {
      simulation_rows: [
        { id: 'row-1', description: 'Baseline', year: 2025, batteryScale: '1', batteryCapacity: '15' },
        { id: 'row-2', description: 'High BESS', year: 2025, batteryScale: '2', batteryCapacity: '15' },
      ],
    },
    result_summary: {
      'row-1': {
        kpis: { sc: 0.72, ss: 0.30, bess: 0.45, fp: 0.25, cap: 15, cost: 20000 },
        series: makeTroefSeries(),
        soc_start: 0.5,
        hidden_fields: {},
      },
      'row-2': {
        kpis: { sc: 0.80, ss: 0.27, bess: 0.60, fp: 0.25, cap: 30, cost: 24500 },
        series: makeTroefSeries(),
        soc_start: 0.5,
        hidden_fields: {},
      },
    },
  }
}

describe('EnvironmentVisualizationClient', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    vi.mocked(getEnvironment).mockResolvedValue(environment)
    vi.mocked(getScenarios).mockResolvedValue([])
    vi.mocked(listEnvironmentRuns).mockResolvedValue([])
    vi.mocked(createEnvironmentRun).mockResolvedValue(run('QUEUED'))
  })

  it('reports a finished run whose results cannot be loaded instead of waiting on it forever', async () => {
    // The poller sees the run finish; the follow-up read of its results fails.
    vi.mocked(getEnvironmentRun)
      .mockResolvedValueOnce(run('COMPLETED'))
      .mockRejectedValueOnce(new Error('Network down'))
    render(
      <HeaderStateProvider>
        <EnvironmentVisualizationClient id="3" />
      </HeaderStateProvider>,
    )

    fireEvent.click(await screen.findByRole('button', { name: 'Plot' }))

    expect(await screen.findByText('The run finished, but its results could not be loaded.')).toBeInTheDocument()
    expect(screen.queryByRole('status')).not.toBeInTheDocument()
  })

  it('badges fallback preview charts and KPIs as sample data until real hourly results load', async () => {
    vi.mocked(getEnvironment).mockResolvedValue(twoScenarioEnvironment)
    render(
      <HeaderStateProvider>
        <EnvironmentVisualizationClient id="3" />
      </HeaderStateProvider>,
    )

    expect(await screen.findByText('Sample preview data')).toBeInTheDocument()
    expect(screen.getAllByText('Sample preview')).toHaveLength(2)

    const deltaStrip = screen.getByTestId('comparison-delta-strip')
    expect(within(deltaStrip).getByText('Sample estimate')).toBeInTheDocument()
    expect(within(deltaStrip).getByText('vs Baseline')).toBeInTheDocument()

    // Opening the KPI sheet labels fallback metrics as Sample estimate
    fireEvent.click(screen.getByRole('button', { name: 'Run KPIs for Baseline' }))
    expect(await screen.findByText('Run KPIs')).toBeInTheDocument()
    expect(screen.getAllByText('Sample estimate').length).toBeGreaterThanOrEqual(2)
  })

  it('hides sample badges and renders stored-run Secondary minus Primary KPI deltas when real results exist', async () => {
    vi.mocked(getEnvironment).mockResolvedValue(twoScenarioEnvironment)
    vi.mocked(listEnvironmentRuns).mockResolvedValue([completedTwoScenarioRun()])
    render(
      <HeaderStateProvider>
        <EnvironmentVisualizationClient id="3" />
      </HeaderStateProvider>,
    )

    const deltaStrip = await screen.findByTestId('comparison-delta-strip')
    expect(screen.queryByText('Sample preview data')).not.toBeInTheDocument()
    expect(screen.queryByText('Sample preview')).not.toBeInTheDocument()
    expect(within(deltaStrip).getByText('Stored runs')).toBeInTheDocument()
    expect(within(deltaStrip).getByText('vs Baseline')).toBeInTheDocument()

    // SC: 80.0 - 72.0 = +8.0 pp (success)
    const scDelta = within(deltaStrip).getByTestId('delta-SC')
    expect(scDelta).toHaveTextContent('+8.0 pp')
    expect(scDelta.querySelector('[data-tone="success"]')).not.toBeNull()

    // SS: 27.0 - 30.0 = -3.0 pp (danger)
    const ssDelta = within(deltaStrip).getByTestId('delta-SS')
    expect(ssDelta).toHaveTextContent('−3.0 pp')
    expect(ssDelta.querySelector('[data-tone="danger"]')).not.toBeNull()

    // FP: 25.0 - 25.0 = 0.0 pp (neutral)
    const fpDelta = within(deltaStrip).getByTestId('delta-FP')
    expect(fpDelta).toHaveTextContent('0.0 pp')
    expect(fpDelta.querySelector('[data-tone="neutral"]')).not.toBeNull()

    // Cost (Annual revenue): 24500 - 20000 = +€4,500 (success)
    const costDelta = within(deltaStrip).getByTestId('delta-Cost')
    expect(costDelta).toHaveTextContent('+€4,500')
    expect(costDelta.querySelector('[data-tone="success"]')).not.toBeNull()

    // KPI sheet should display Stored run badge
    fireEvent.click(screen.getByRole('button', { name: 'Run KPIs for Baseline' }))
    expect(await screen.findByText('Stored run')).toBeInTheDocument()
  })

  it('says which stored results used sample files or had no PV file', async () => {
    vi.mocked(getEnvironment).mockResolvedValue(twoScenarioEnvironment)
    const sampleRun = completedTwoScenarioRun()
    const results = sampleRun.result_summary as Record<string, Record<string, unknown>>
    results['row-1'].inputs = { demand: { source: 'upload', file: 'mine.csv' }, pv: { source: 'none' } }
    results['row-2'].inputs = {
      demand: { source: 'sample', file: 'demand_kw.csv' },
      pv: { source: 'sample', file: 'pv_kw.csv' },
    }
    vi.mocked(listEnvironmentRuns).mockResolvedValue([sampleRun])
    render(
      <HeaderStateProvider>
        <EnvironmentVisualizationClient id="3" />
      </HeaderStateProvider>,
    )

    expect(await screen.findByText('Hourly dispatch · 2025 · 30 kWh battery · sample demand and PV')).toBeInTheDocument()
    expect(screen.getByText('Hourly dispatch · 2025 · 15 kWh battery · no PV file, counted as 0')).toBeInTheDocument()
    expect(screen.getAllByText('Sample data')).toHaveLength(1)
  })

  it('names the stored result that comes from the calculation that reset the battery every day', async () => {
    vi.mocked(getEnvironment).mockResolvedValue(twoScenarioEnvironment)
    const oldRun = completedTwoScenarioRun()
    delete (oldRun.result_summary as Record<string, Record<string, unknown>>)['row-2'].soc_start
    vi.mocked(listEnvironmentRuns).mockResolvedValue([oldRun])
    render(
      <HeaderStateProvider>
        <EnvironmentVisualizationClient id="3" />
      </HeaderStateProvider>,
    )

    expect(await screen.findByText('Hourly dispatch · 2025 · 30 kWh battery · battery reset every day')).toBeInTheDocument()
    expect(screen.getByText('Hourly dispatch · 2025 · 15 kWh battery')).toBeInTheDocument()
    expect(screen.getAllByText('Battery reset every day')).toHaveLength(1)
  })

  it('splits the net battery line by direction on request and keeps it when the run cannot be split', async () => {
    vi.mocked(getEnvironment).mockResolvedValue(twoScenarioEnvironment)
    vi.mocked(listEnvironmentRuns).mockResolvedValue([completedTwoScenarioRun()])
    vi.mocked(getRunBatteryFlows).mockImplementation(async (_token, _envId, _runId, simulationId) =>
      simulationId === 'row-1'
        ? {
            flows: {
              pv_to_battery: [0, 0, 2, 0],
              grid_to_battery: [0, 0, 0, 0],
              battery_to_demand: [0, 0, 0, 1],
              battery_to_grid: [0, 0, 0, 0],
            },
            reason: null,
            failed_hours: 0,
          }
        : { flows: null, reason: 'power_balance', failed_hours: 1200 },
    )
    render(
      <HeaderStateProvider>
        <EnvironmentVisualizationClient id="3" />
      </HeaderStateProvider>,
    )

    const netLines = () => screen.queryAllByRole('button', { name: 'Toggle Battery visibility' })
    const split = await screen.findByRole('button', { name: 'Battery flows for Baseline' })
    expect(netLines()).toHaveLength(2)
    expect(getRunBatteryFlows).not.toHaveBeenCalled()

    fireEvent.click(split)
    expect(await screen.findByRole('button', { name: 'Toggle PV → battery visibility' })).toHaveTextContent('2.0 kWh')
    expect(screen.getByRole('button', { name: 'Toggle Grid → battery visibility' })).toHaveTextContent('0 kWh')
    expect(screen.getByText(/split by convention, not measured/)).toBeInTheDocument()
    expect(netLines()).toHaveLength(1)

    fireEvent.click(screen.getByRole('button', { name: 'Battery flows for High BESS' }))
    expect(await screen.findByText(/Not split by direction.*1,200 hours/)).toBeInTheDocument()
    expect(netLines()).toHaveLength(1)

    fireEvent.click(split)
    expect(netLines()).toHaveLength(2)
  })

  it.each([
    ['soc', 'SoC'],
    ['pv', 'PV generation'],
    ['grid_import', 'Grid'],
    ['grid_export', 'Grid'],
    ['battery_charge', 'Battery'],
    ['battery_discharge', 'Battery'],
  ] as const)('draws the other lines and says why there is no split when a run did not store %s', async (missing, line) => {
    const stored = completedTwoScenarioRun()
    const series: TroefSeries = makeTroefSeries()
    delete series[missing]
    stored.selected_simulation_ids = ['row-1']
    stored.result_summary = {
      'row-1': { kpis: { sc: 0.72, ss: 0.3, bess: 0.45, fp: 0.25, cap: 15, cost: 20000 }, series, hidden_fields: {} },
    } as EnvironmentRun['result_summary']
    vi.mocked(getEnvironment).mockResolvedValue(twoScenarioEnvironment)
    vi.mocked(listEnvironmentRuns).mockResolvedValue([stored])
    vi.mocked(getRunBatteryFlows).mockResolvedValue({ flows: null, reason: 'incomplete', failed_hours: 0 })
    render(
      <HeaderStateProvider>
        <EnvironmentVisualizationClient id="3" />
      </HeaderStateProvider>,
    )

    fireEvent.click(await screen.findByRole('button', { name: 'Battery flows for Baseline' }))
    expect(await screen.findByText(/Not split by direction.*missing from this run/)).toBeInTheDocument()
    const chart = within(screen.getAllByLabelText('Chart series filter')[0])
    const drawn = chart.getAllByRole('button').map((button) => button.getAttribute('aria-label'))
    expect(drawn).toEqual(
      ['PV generation', 'Base load', 'Grid', 'Battery', 'SoC']
        .filter((label) => label !== line)
        .map((label) => `Toggle ${label} visibility`),
    )
  })

  it('renders an inline CTA linking to the environment when no experiments exist', async () => {
    vi.mocked(getEnvironment).mockResolvedValue({
      ...environment,
      metadata: { simulation_rows: [] } as Environment['metadata'],
    })
    render(
      <HeaderStateProvider>
        <EnvironmentVisualizationClient id="3" />
      </HeaderStateProvider>,
    )

    expect(await screen.findByText('No experiments to visualize')).toBeInTheDocument()
    const cta = screen.getByRole('link', { name: 'Open environment' })
    expect(cta).toHaveAttribute('href', '/environments/3')
  })
})
