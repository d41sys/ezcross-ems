import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { DashboardClient } from '@/components/dashboard/dashboard-client'
import { getEnvironments, getExperimentResults, getExperiments, type Environment, type Experiment } from '@/lib/api'
import type * as ApiModule from '@/lib/api'

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn() }),
}))

vi.mock('next-auth/react', () => ({
  useSession: () => ({ data: { user: { name: 'Alex Doe', accessToken: 'token' } }, status: 'authenticated' }),
}))

vi.mock('@/components/agent/agent-provider', () => ({
  useAgent: () => ({ draft: '', setDraft: vi.fn(), open: vi.fn(), isOpen: false, send: vi.fn(), pending: false, enqueue: vi.fn() }),
}))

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

describe('DashboardClient', () => {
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
})
