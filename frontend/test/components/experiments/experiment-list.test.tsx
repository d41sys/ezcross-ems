import { describe, expect, it } from 'vitest'
import { fireEvent, render, screen } from '@testing-library/react'
import { ExperimentList } from '@/components/experiments/experiment-list'
import type { Experiment } from '@/lib/api/experiments'

const BASE: Experiment = {
  id: 1,
  name: 'Day-ahead demand forecast',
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
  kpiIds: ['rmse', 'mape'],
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

const EXPERIMENTS: Experiment[] = [
  BASE,
  {
    ...BASE,
    id: 2,
    name: 'Battery dispatch optimisation',
    service: 'optimisation',
    status: 'running',
    targetColumn: null,
    baselineColumn: null,
    covariateColumns: [],
    algorithmIds: ['mpc'],
  },
]

describe('ExperimentList', () => {
  it('summarizes the run inventory before the list', () => {
    render(<ExperimentList experiments={EXPERIMENTS} onOpen={() => {}} onEdit={() => {}} onDelete={() => {}} />)

    // Phase 3a: unified table design - no separate summary chips
    expect(screen.getByText('Day-ahead demand forecast')).toBeInTheDocument()
    expect(screen.getByText('Battery dispatch optimisation')).toBeInTheDocument()
  })

  it('filters by forecasting service', () => {
    render(<ExperimentList experiments={EXPERIMENTS} onOpen={() => {}} onEdit={() => {}} onDelete={() => {}} />)

    // Phase 3a: filter moved into a Select dropdown
    fireEvent.click(screen.getByRole('combobox', { name: 'Filter experiments' }))
    fireEvent.click(screen.getByRole('option', { name: 'Forecasting' }))

    expect(screen.getByText('Day-ahead demand forecast')).toBeInTheDocument()
    expect(screen.queryByText('Battery dispatch optimisation')).not.toBeInTheDocument()
  })

  it('uses the compact empty banner when there are no runs', () => {
    render(<ExperimentList experiments={[]} onOpen={() => {}} onEdit={() => {}} onDelete={() => {}} />)

    expect(screen.getByText('No experiments yet')).toBeInTheDocument()
    expect(screen.getByText('Use New experiment to run forecasting or optimisation models.')).toBeInTheDocument()
    expect(screen.queryByText('Empty State')).not.toBeInTheDocument()
  })

  it('switches between table and card list views', () => {
    render(
      <ExperimentList
        experiments={EXPERIMENTS}
        onOpen={() => {}}
        onEdit={() => {}}
        onDelete={() => {}}
        onDuplicate={() => {}}
      />,
    )

    expect(screen.getByRole('table')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('radio', { name: 'Card view' }))
    expect(screen.queryByRole('table')).not.toBeInTheDocument()
    expect(screen.getByRole('list', { name: 'Experiment list' })).toBeInTheDocument()
    expect(screen.getAllByLabelText('Duplicate experiment')).toHaveLength(2)
  })
})
