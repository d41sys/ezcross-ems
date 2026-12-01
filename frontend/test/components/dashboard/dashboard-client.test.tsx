import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { DashboardClient } from '@/components/dashboard/dashboard-client'
import { getEnvironments, getExperimentResults, getExperiments, type Environment, type Experiment } from '@/lib/api'
import type * as ApiModule from '@/lib/api'
import type * as ChartModule from '@/components/charts/energy-time-series-chart'

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn() }),
}))

vi.mock('next-auth/react', () => ({
  useSession: () => ({ data: { user: { name: 'Alex Doe', accessToken: 'token' } }, status: 'authenticated' }),
}))

vi.mock('@/components/agent/agent-provider', () => ({ useAgent: () => agent }))

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof ApiModule>()),
  getEnvironments: vi.fn(),
  getExperiments: vi.fn(),
  getExperimentResults: vi.fn(),
}))

const environment = (id: number, name: string, environment_type: Environment['environment_type']): Environment => ({
  id,
  name,
  description: null,
  environment_type,
  status: 'PUBLISHED',
  country: 'NL',
  latitude: null,
  longitude: null,
  metadata: null,
  created_at: '2026-04-22T10:00:00.000Z',
  updated_at: '2026-04-22T10:00:00.000Z',
})

const environments = [environment(7, 'Amsterdam District', 'BUILDING'), environment(9, 'Rotterdam LEC', 'LEC')]

const run: Experiment = {
  id: 40,
  name: 'LEC dispatch',
  environmentId: 9,
  environmentName: 'Rotterdam LEC',
  engineId: 'metalearn',
  engineName: 'metalearn',
  service: 'optimisation',
  datasetId: 2,
  targetColumn: null,
  baselineColumn: null,
  covariateColumns: [],
  algorithmIds: ['metalearn_gurobi_aggregator'],
  kpiIds: [],
  status: 'completed',
  progressPct: 100,
  logs: [],
  results: null,
  errorMessage: null,
  createdAt: '2026-05-12T15:10:00Z',
  completedAt: '2026-05-12T15:11:00Z',
  durationSec: 4,
  forecastHorizonDays: 1,
}

// The agent pane's state is the provider's; the bar only reads and calls it.
const agent = vi.hoisted(() => ({
  draft: '',
  setDraft: vi.fn(),
  open: vi.fn(),
  isOpen: false,
  send: vi.fn(),
  pending: false,
  enqueue: vi.fn(),
  newConversation: vi.fn(),
}))

// echarts needs a canvas; the chart is only asked what it was given.
vi.mock('@/components/charts/energy-time-series-chart', async (importOriginal) => ({
  ...(await importOriginal<typeof ChartModule>()),
  EnergyTimeSeriesChart: ({ labels, series }: { labels: string[]; series: { values: number[] }[] }) => (
    <div data-testid="dispatch-chart">
      {labels.length} samples, pv {series[0].values[0]} to {series[0].values[labels.length - 1]}
    </div>
  ),
}))

describe('DashboardClient', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    agent.draft = ''
    agent.send.mockResolvedValue(true)
  })

  beforeEach(() => {
    vi.mocked(getEnvironments).mockResolvedValue(environments)
    vi.mocked(getExperiments).mockResolvedValue([run, { ...run, id: 41, service: 'forecasting', environmentId: 7 }])
    vi.mocked(getExperimentResults).mockResolvedValue({
      metrics: { aggregator_margin_eur: 13.69, self_sufficiency_pct: 1.4 },
      buildingNames: ['North Office', 'South Housing'],
      buildingChartData: {},
    })
  })

  it('puts the environment with the newest run first and shows that run, its configuration and figures', async () => {
    render(<DashboardClient />)

    const tabs = await screen.findAllByRole('tab')
    // Forecast runs do not count: only Rotterdam has an optimisation run, so it leads and is selected.
    expect(tabs[0]).toHaveAccessibleName(/^Rotterdam LEC, Energy community, 1 run/)
    expect(tabs[0]).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByRole('heading', { level: 2, name: 'LEC dispatch' })).toBeInTheDocument()
    expect(screen.getByText('Gurobi aggregator').closest('[title]')).toHaveAttribute('title', 'metalearn_gurobi_aggregator')
    expect(screen.getByRole('link', { name: 'Open result' })).toHaveAttribute('href', '/optimization/run/40')
    expect(await screen.findByText('Aggregator margin')).toBeInTheDocument()
    expect(screen.queryByText('Cost saving')).not.toBeInTheDocument()
    expect(getExperimentResults).toHaveBeenCalledTimes(1)
  })

  it('shows what an environment is when it has no run, without reading any result', async () => {
    render(<DashboardClient />)

    fireEvent.mouseDown(await screen.findByRole('tab', { name: /^Amsterdam District/ }))
    expect(await screen.findByText('No optimisation result yet')).toBeInTheDocument()
    expect(screen.getByText('Published')).toBeInTheDocument()
    expect(getExperimentResults).toHaveBeenCalledTimes(1)
  })

  it('points to the environments page when there are none', async () => {
    vi.mocked(getEnvironments).mockResolvedValue([])
    render(<DashboardClient />)

    expect(await screen.findByText('No environments yet')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /new environment/i })).toHaveAttribute('href', '/environments')
  })

  it('says Home did not load and retries', async () => {
    vi.mocked(getEnvironments).mockRejectedValueOnce(new Error('API error 502'))
    render(<DashboardClient />)

    fireEvent.click(await screen.findByRole('button', { name: 'Retry' }))
    await waitFor(() => expect(screen.getByRole('heading', { level: 2, name: 'LEC dispatch' })).toBeInTheDocument())
  })

  it('opens the bar to examples on focus without opening the agent pane, and sends into the pane only on submit', async () => {
    render(<DashboardClient />)
    const input = await screen.findByRole('textbox', { name: 'Ask the AI agent' })
    expect(screen.queryByRole('button', { name: 'Explain the dispatch of EXP-40' })).not.toBeInTheDocument()

    fireEvent.focus(input)
    expect(screen.getByRole('button', { name: 'Explain the dispatch of EXP-40' })).toBeInTheDocument()
    expect(screen.getByText(/Rotterdam LEC · EXP-40 · North Office/)).toBeInTheDocument()
    fireEvent.change(input, { target: { value: 'hi' } })
    expect(agent.setDraft).toHaveBeenCalledWith('hi')
    expect(agent.open).not.toHaveBeenCalled()

    fireEvent.click(screen.getByRole('button', { name: 'Explain the dispatch of EXP-40' }))
    expect(agent.setDraft).toHaveBeenLastCalledWith('Explain the dispatch of EXP-40')

    // The provider owns the text; the mock is stale until the bar renders again.
    agent.draft = 'Explain EXP-40'
    fireEvent.blur(input)
    fireEvent.focus(input)
    fireEvent.submit(input.closest('form')!)
    await waitFor(() => expect(agent.send).toHaveBeenCalledWith('Explain EXP-40'))
    expect(agent.open).toHaveBeenCalled()
    expect(agent.newConversation).not.toHaveBeenCalled()
  })

  it('steps through the days of the dispatch by its own time steps and stops at the first and last day', async () => {
    // 48 hourly steps: the clock wraps at 24, the time step does not.
    vi.mocked(getExperimentResults).mockResolvedValue({
      metrics: {},
      chartData: Array.from({ length: 48 }, (_, step) => ({ t: `${String(step % 24).padStart(2, '0')}:00`, timeStep: step, pv: step })),
    })
    render(<DashboardClient />)

    expect(await screen.findByTestId('dispatch-chart')).toHaveTextContent('24 samples, pv 0 to 23')
    expect(screen.getByRole('button', { name: 'Previous day' })).toBeDisabled()
    fireEvent.click(screen.getByRole('button', { name: 'Next day' }))
    expect(screen.getByTestId('dispatch-chart')).toHaveTextContent('24 samples, pv 24 to 47')
    expect(screen.getByRole('button', { name: 'Next day' })).toBeDisabled()
    expect(screen.getByRole('combobox', { name: 'Choose day' })).toHaveTextContent('Day 2')
  })

  it('keeps the day picker visible and disables both bounds for a single-day result', async () => {
    vi.mocked(getExperimentResults).mockResolvedValue({
      metrics: {},
      chartData: Array.from({ length: 24 }, (_, step) => ({ t: `${String(step).padStart(2, '0')}:00`, timeStep: step, pv: step })),
    })
    render(<DashboardClient />)

    expect(await screen.findByTestId('dispatch-chart')).toHaveTextContent('24 samples, pv 0 to 23')
    expect(screen.getByRole('combobox', { name: 'Choose day' })).toHaveTextContent('Day 1')
    expect(screen.getByRole('button', { name: 'Previous day' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Next day' })).toBeDisabled()
  })
})
