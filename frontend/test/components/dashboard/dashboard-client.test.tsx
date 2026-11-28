import { fireEvent, render, screen, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { DashboardClient } from '@/components/dashboard/dashboard-client'
import { getEnvironments, getExperiments, type Environment, type Experiment } from '@/lib/api'
import type * as ApiModule from '@/lib/api'
import { getActivity } from '@/lib/api/activity'
import { getSchedules } from '@/lib/api/schedules'

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn() }),
}))

vi.mock('next-auth/react', () => ({
  useSession: () => ({ data: { user: { name: 'Alex Doe', accessToken: 'token' } }, status: 'authenticated' }),
}))

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof ApiModule>()),
  getEnvironments: vi.fn(),
  getExperiments: vi.fn(),
}))

vi.mock('@/lib/api/schedules', () => ({
  getSchedules: vi.fn(),
}))

vi.mock('@/lib/api/activity', () => ({
  getActivity: vi.fn(),
}))

const environments: Environment[] = [
  {
    id: 7,
    name: 'Amsterdam District',
    description: 'Mixed-use district with storage and PV.',
    environment_type: 'BUILDING',
    status: 'PUBLISHED',
    country: 'NL',
    latitude: null,
    longitude: null,
    metadata: null,
    created_at: '2026-04-23T08:30:00.000Z',
    updated_at: '2026-04-23T08:30:00.000Z',
  },
  {
    id: 9,
    name: 'Rotterdam LEC',
    description: 'Community orchestration workspace.',
    environment_type: 'LEC',
    status: 'DRAFT',
    country: 'NL',
    latitude: null,
    longitude: null,
    metadata: null,
    created_at: '2026-04-22T10:00:00.000Z',
    updated_at: '2026-04-22T10:00:00.000Z',
  },
]

const experiment: Experiment = {
  id: 3,
  name: 'MPC Optimisation - LEC District',
  environmentId: 9,
  environmentName: 'Rotterdam LEC',
  engineId: 'pypsa',
  engineName: 'PyPSA',
  service: 'optimisation',
  datasetId: 2,
  targetColumn: null,
  baselineColumn: null,
  covariateColumns: [],
  algorithmIds: ['mpc'],
  kpiIds: ['cost_saving'],
  status: 'running',
  progressPct: 47,
  logs: [],
  results: null,
  errorMessage: null,
  createdAt: '2026-05-12T15:10:00Z',
  completedAt: null,
  durationSec: null,
  forecastHorizonDays: 1,
}

describe('DashboardClient', () => {
  beforeEach(() => {
    vi.mocked(getEnvironments).mockResolvedValue(environments)
    vi.mocked(getExperiments).mockResolvedValue([
      experiment,
      { ...experiment, id: 4, name: 'Load forecast', engineName: 'LightGBM', service: 'forecasting', status: 'completed', forecastTaskId: 11 },
      { ...experiment, id: 5, name: 'Ad-hoc forecast', engineName: 'LightGBM', service: 'forecasting', status: 'completed', forecastTaskId: null },
    ])
    vi.mocked(getSchedules).mockResolvedValue([])
    vi.mocked(getActivity).mockResolvedValue({ items: [], total: 0, hasMore: false })
  })

  it('renders the portfolio overview with stats and links runs into their own flows', async () => {
    render(<DashboardClient />)

    expect(await screen.findByRole('heading', { level: 1, name: /, Alex\.$/ })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /amsterdam district environment/i })).toHaveAttribute('href', '/environments/7')
    expect(screen.getByRole('region', { name: 'Environments' })).toBeInTheDocument()
    expect(screen.getByRole('region', { name: 'Recent activity' })).toBeInTheDocument()
    expect(screen.getByTestId('dashboard-kpi-published')).toHaveTextContent(/Published\s*1/)

    // Runs never link into the hidden /experiments pages.
    expect(screen.getByRole('link', { name: /mpc optimisation/i })).toHaveAttribute('href', '/optimization/run/3')
    expect(screen.getByRole('link', { name: /load forecast run/i })).toHaveAttribute('href', '/forecasting/11/result/4')
    expect(screen.queryByRole('link', { name: /ad-hoc forecast/i })).not.toBeInTheDocument()
    expect(screen.getByText('PyPSA / optimisation')).toBeInTheDocument()
    expect(screen.getByTestId('dashboard-runs-count')).toHaveTextContent('3')
    expect(screen.getByText('No scheduled runs')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'View all activity' })).toHaveAttribute('href', '/dashboard/activity')
  })

  it('shows recent activity from the change log, and a fallback when it fails', async () => {
    vi.mocked(getActivity).mockResolvedValue({
      items: [
        {
          id: 'experiment:4:ran',
          category: 'forecast',
          action: 'ran',
          objectType: 'experiment',
          objectId: 4,
          objectName: 'Load forecast',
          status: 'completed',
          detail: 'lightgbm',
          environmentId: 9,
          environmentName: 'Rotterdam LEC',
          forecastTaskId: 11,
          scheduleId: null,
          actorName: 'Alex Doe',
          occurredAt: '2026-05-12T15:10:00Z',
        },
      ],
      total: 1,
      hasMore: false,
    })
    const { unmount } = render(<DashboardClient />)
    const recent = within(await screen.findByRole('region', { name: 'Recent activity' }))
    expect(recent.getByRole('link', { name: 'Load forecast' })).toHaveAttribute('href', '/forecasting/11/result/4')
    expect(recent.getByText(/ran forecast/)).toBeInTheDocument()
    unmount()

    vi.mocked(getActivity).mockRejectedValue(new Error('API error 500'))
    render(<DashboardClient />)
    expect(await screen.findByText('Activity unavailable')).toBeInTheDocument()
    expect(screen.getByRole('region', { name: 'Environments' })).toBeInTheDocument()
  })

  it('opens the create-environment dialog from the header and links to a new forecast', async () => {
    render(<DashboardClient />)

    expect(await screen.findByRole('link', { name: /new forecast/i })).toHaveAttribute('href', '/forecasting/new')
    fireEvent.click(screen.getByRole('button', { name: /new environment/i }))

    expect(await screen.findByRole('dialog', { name: 'New environment' })).toBeInTheDocument()
  })

  it('filters environments by search text and type, and resets an empty result', async () => {
    render(<DashboardClient />)

    const search = await screen.findByRole('searchbox', { name: 'Search environments' })
    fireEvent.change(search, { target: { value: 'rotterdam' } })
    expect(screen.queryByRole('link', { name: /amsterdam district environment/i })).not.toBeInTheDocument()
    expect(screen.getByRole('link', { name: /rotterdam lec environment/i })).toBeInTheDocument()

    fireEvent.click(screen.getByRole('radio', { name: 'Buildings' }))
    expect(screen.getByText('No matching environments')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: /reset filters/i }))
    expect(screen.getByRole('link', { name: /amsterdam district environment/i })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /rotterdam lec environment/i })).toBeInTheDocument()
  })

  it('shows the empty state and a load error when environments fail', async () => {
    vi.mocked(getEnvironments).mockRejectedValue(new Error('API error 502'))
    render(<DashboardClient />)

    expect(await screen.findByText('Failed to load environments: API error 502')).toBeInTheDocument()
    expect(screen.getByText('No environments yet')).toBeInTheDocument()
  })
})
