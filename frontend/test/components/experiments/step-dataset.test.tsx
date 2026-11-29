import { fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { StepDataset } from '@/components/experiments/wizard-steps/step-dataset'
import type { Dataset } from '@/lib/api/datasets'

const dataset: Dataset = {
  id: 1,
  name: 'building-load.csv',
  description: null,
  file_type: 'CSV',
  category: 'DEMAND',
  file_size_bytes: 2048,
  row_count: 96,
  metadata_: {
    columns: ['timestamp', 'load_kw', 'temperature_c', 'hour'],
    resolution_minutes: 15,
  },
  tags: [],
  uploaded_by: 1,
  created_at: '2026-05-14T00:00:00Z',
  updated_at: '2026-05-14T00:00:00Z',
}

describe('StepDataset', () => {
  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('shows forecasting target and covariate controls from dataset columns', () => {
    const onChange = vi.fn()
    const onTargetColumnChange = vi.fn()
    const onCovariateColumnsChange = vi.fn()
    const onForecastHorizonChange = vi.fn()

    render(
      <StepDataset
        datasets={[dataset]}
        value={1}
        service="forecasting"
        targetColumn="load_kw"
        baselineColumn={null}
        covariateColumns={['temperature_c']}
        forecastHorizonDays={1}
        forecastHorizonSteps={null}
        onChange={onChange}
        onTargetColumnChange={onTargetColumnChange}
        onBaselineColumnChange={vi.fn()}
        onCovariateColumnsChange={onCovariateColumnsChange}
        onForecastHorizonChange={onForecastHorizonChange}
        onForecastHorizonStepsChange={vi.fn()}
      />,
    )

    expect(screen.getByText('Forecast target')).toBeInTheDocument()
    expect(screen.getByText('Covariates')).toBeInTheDocument()
    expect(screen.getByText('load_kw')).toBeInTheDocument()
    expect(screen.getByLabelText('temperature_c')).toBeChecked()

    fireEvent.click(screen.getByLabelText('hour'))

    expect(onCovariateColumnsChange).toHaveBeenCalledWith(['temperature_c', 'hour'])
  })

  it('renders step-based forecast horizon labels from dataset resolution', () => {
    const onForecastHorizonChange = vi.fn()
    const onForecastHorizonStepsChange = vi.fn()

    render(
      <StepDataset
        datasets={[dataset]}
        value={1}
        service="forecasting"
        targetColumn="load_kw"
        baselineColumn={null}
        covariateColumns={[]}
        forecastHorizonDays={1}
        forecastHorizonSteps={null}
        onChange={vi.fn()}
        onTargetColumnChange={vi.fn()}
        onBaselineColumnChange={vi.fn()}
        onCovariateColumnsChange={vi.fn()}
        onForecastHorizonChange={onForecastHorizonChange}
        onForecastHorizonStepsChange={onForecastHorizonStepsChange}
      />,
    )

    expect(screen.getByText('Forecast horizon')).toBeInTheDocument()
    expect(screen.getByText('15 min')).toBeInTheDocument()
    expect(screen.getByText('1 hour')).toBeInTheDocument()
    expect(screen.getByText('24 hours')).toBeInTheDocument()

    fireEvent.click(screen.getByText('15 min'))
    expect(onForecastHorizonStepsChange).toHaveBeenCalledWith(1)
    expect(onForecastHorizonChange).not.toHaveBeenCalled()
  })

  it('does not attach resize observers while rendering dataset panels', () => {
    const ResizeObserverMock = vi.fn(() => ({
      observe: vi.fn(),
      unobserve: vi.fn(),
      disconnect: vi.fn(),
    }))
    vi.stubGlobal('ResizeObserver', ResizeObserverMock)

    render(
      <StepDataset
        datasets={[dataset]}
        value={1}
        service="forecasting"
        targetColumn="load_kw"
        baselineColumn={null}
        covariateColumns={['temperature_c']}
        forecastHorizonDays={60}
        forecastHorizonSteps={null}
        onChange={vi.fn()}
        onTargetColumnChange={vi.fn()}
        onBaselineColumnChange={vi.fn()}
        onCovariateColumnsChange={vi.fn()}
        onForecastHorizonChange={vi.fn()}
        onForecastHorizonStepsChange={vi.fn()}
      />,
    )

    expect(ResizeObserverMock).not.toHaveBeenCalled()
  })

  it('paint-contains the covariate list for smooth nested scrolling', () => {
    render(
      <StepDataset
        datasets={[dataset]}
        value={1}
        service="forecasting"
        targetColumn="load_kw"
        baselineColumn={null}
        covariateColumns={['temperature_c']}
        forecastHorizonDays={60}
        forecastHorizonSteps={null}
        onChange={vi.fn()}
        onTargetColumnChange={vi.fn()}
        onBaselineColumnChange={vi.fn()}
        onCovariateColumnsChange={vi.fn()}
        onForecastHorizonChange={vi.fn()}
        onForecastHorizonStepsChange={vi.fn()}
      />,
    )

    const covariate = screen.getByLabelText('temperature_c')
    const covariateList = covariate.closest('[data-scroll-region="forecast-covariates"]')
    expect(covariateList).toHaveClass('[contain:layout_paint]')
    expect(covariateList).not.toHaveClass('[content-visibility:auto]')
    expect(covariateList).toHaveClass('scrollbar-y-visible')
    expect(covariateList).not.toHaveClass('overflow-y-auto')
  })
})
