import { describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, within } from '@testing-library/react'
import { ExperimentsClient } from '@/components/experiments/experiments-client'
import { deleteExperiment, getExperiments, type Experiment } from '@/lib/api/experiments'

vi.mock('next/navigation', () => ({
  useSearchParams: () => new URLSearchParams(),
}))

// The wizard is closed and out of scope here; it would otherwise fetch engines and datasets.
vi.mock('@/components/experiments/experiment-wizard', () => ({
  ExperimentWizard: () => null,
}))

vi.mock('@/lib/api/environments', () => ({
  getEnvironments: vi.fn(async () => []),
}))

vi.mock('@/lib/api/experiments', () => ({
  getExperiments: vi.fn(),
  deleteExperiment: vi.fn(),
  cloneExperiment: vi.fn(),
}))

const EXPERIMENT: Experiment = {
  id: 1,
  name: 'Day-ahead demand forecast',
  environmentId: 1,
  environmentName: 'Building A',
  engineId: 'innova',
  engineName: 'innova',
  service: 'forecasting',
  datasetId: 1,
  targetColumn: 'load_kw',
  baselineColumn: null,
  covariateColumns: [],
  algorithmIds: ['lightgbm'],
  kpiIds: ['rmse'],
  status: 'completed',
  progressPct: 100,
  logs: [],
  results: null,
  errorMessage: null,
  createdAt: '2026-05-03T14:32:00Z',
  completedAt: '2026-05-03T14:36:13Z',
  durationSec: 253,
  forecastHorizonDays: 1,
}

describe('ExperimentsClient', () => {
  it('keeps an experiment listed when deleting it fails', async () => {
    vi.mocked(getExperiments).mockResolvedValue([EXPERIMENT])
    vi.mocked(deleteExperiment).mockRejectedValue(new Error('500'))
    render(<ExperimentsClient token="t" />)
    await screen.findByText('Day-ahead demand forecast')

    fireEvent.click(screen.getByRole('button', { name: 'Delete experiment' }))
    fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Delete' }))

    // The experiment still exists on the server, so the list must still show it next to the error.
    expect(await screen.findByText('Failed to delete experiment.')).toBeInTheDocument()
    expect(screen.getByText('Day-ahead demand forecast')).toBeInTheDocument()
  })
})
