import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { SchedulesClient } from '@/components/schedules/schedules-client'
import { getExperiments } from '@/lib/api/experiments'
import type { Schedule } from '@/lib/api/schedules'

vi.mock('next-auth/react', () => ({
  useSession: () => ({ data: { user: { accessToken: 'test-token' } } }),
}))

vi.mock('@/lib/api/experiments', () => ({
  getExperiments: vi.fn(),
}))

const sampleSchedule: Schedule = {
  id: 1,
  ownerId: 1,
  name: 'Daily Campus Load',
  templateConfig: {
    name: 'Daily Campus Load',
    environment_id: 1,
    engine_id: 'ezcross',
    service: 'forecasting',
    dataset_id: 1,
    algorithm_ids: ['tide'],
    kpi_ids: ['rmse'],
  },
  cronExpression: '0 6 * * *',
  intervalSeconds: null,
  enabled: true,
  nextRunAt: '2026-06-02T06:00:00Z',
  lastRunExperimentId: null,
  createdAt: '2026-06-01T00:00:00Z',
  recentRuns: [],
}

describe('SchedulesClient', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('shows a non-blocking warning alert with Retry when loading experiment metrics fails', async () => {
    vi.mocked(getExperiments)
      .mockRejectedValueOnce(new Error('Experiments service unavailable'))
      .mockResolvedValueOnce([])

    render(
      <SchedulesClient
        schedules={[sampleSchedule]}
        onToggle={vi.fn()}
        onRequestDelete={vi.fn()}
      />,
    )

    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent(/Experiments service unavailable/i)
    // Schedule card still renders while experiment metrics fetch failed.
    expect(screen.getByText('Daily Campus Load')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Retry' }))

    await waitFor(() => expect(screen.queryByRole('alert')).not.toBeInTheDocument())
    expect(getExperiments).toHaveBeenCalledTimes(2)
  })
})
