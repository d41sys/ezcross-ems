import { fireEvent, render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { EnvironmentVisualizationClient } from '@/components/charts/environment-visualization-client'
import { HeaderStateProvider } from '@/components/layout/header-state'
import {
  createEnvironmentRun,
  getEnvironment,
  getEnvironmentRun,
  getScenarios,
  listEnvironmentRuns,
  type Environment,
  type EnvironmentRun,
} from '@/lib/api'
import type * as ApiModule from '@/lib/api'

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

describe('EnvironmentVisualizationClient', () => {
  beforeEach(() => {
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
})
