import { describe, it, expect } from 'vitest'
import { render, screen } from '@testing-library/react'
import { ExperimentCard } from '@/components/experiments/experiment-card'
import type { Experiment } from '@/lib/api/experiments'

const BASE: Experiment = {
  id: 1,
  name: 'LSTM Forecasting — Building A',
  environmentId: 1,
  environmentName: 'Building A',
  engineId: 'pypsa',
  engineName: 'PyPSA',
  service: 'forecasting',
  datasetId: 1,
  targetColumn: 'load_kw',
  baselineColumn: null,
  covariateColumns: ['temperature_c'],
  algorithmIds: ['lstm'],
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

describe('ExperimentCard', () => {
  it('renders experiment name', () => {
    render(<ExperimentCard experiment={BASE} onOpen={() => {}} onEdit={() => {}} onDelete={() => {}} />)
    expect(screen.getByText('LSTM Forecasting — Building A')).toBeTruthy()
  })

  it('shows completed status badge', () => {
    render(<ExperimentCard experiment={BASE} onOpen={() => {}} onEdit={() => {}} onDelete={() => {}} />)
    expect(screen.getByText('Completed')).toBeTruthy()
  })

  it('shows workflow metadata used for run review', () => {
    render(<ExperimentCard experiment={BASE} onOpen={() => {}} onEdit={() => {}} onDelete={() => {}} />)
    expect(screen.getByText('Forecasting')).toBeInTheDocument()
    expect(screen.getByText('PyPSA')).toBeInTheDocument()
    expect(screen.getByText('1 algorithm')).toBeInTheDocument()
    expect(screen.getByText('4m 13s')).toBeInTheDocument()
  })

  it('shows running status for running experiment', () => {
    render(<ExperimentCard experiment={{ ...BASE, status: 'running' }} onOpen={() => {}} onEdit={() => {}} onDelete={() => {}} />)
    expect(screen.getByText('Running')).toBeTruthy()
  })

  it('shows failed status for failed experiment', () => {
    render(<ExperimentCard experiment={{ ...BASE, status: 'failed' }} onOpen={() => {}} onEdit={() => {}} onDelete={() => {}} />)
    expect(screen.getByText('Failed')).toBeTruthy()
  })

  it('shows queued status for queued experiment', () => {
    render(<ExperimentCard experiment={{ ...BASE, status: 'queued' }} onOpen={() => {}} onEdit={() => {}} onDelete={() => {}} />)
    expect(screen.getByText('Queued')).toBeTruthy()
  })

  it('renders as a table row inside a table', () => {
    render(
      <table>
        <tbody>
          <ExperimentCard experiment={BASE} onOpen={() => {}} onEdit={() => {}} onDelete={() => {}} variant="table-row" />
        </tbody>
      </table>,
    )
    expect(screen.getByRole('row')).toBeInTheDocument()
    expect(screen.getByLabelText('Open results for LSTM Forecasting — Building A')).toHaveAttribute('href', '/experiments/1/results')
  })
})
