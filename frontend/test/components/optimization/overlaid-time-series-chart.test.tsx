import { describe, it, expect, vi } from 'vitest'
import { render } from '@testing-library/react'

vi.mock('@/components/charts/echarts-base', () => ({
  EChartsBase: () => <div data-testid="echarts" />,
}))

import { OverlaidTimeSeriesChart } from '@/components/optimization/overlaid-time-series-chart'
import type { AlgorithmData } from '@/components/optimization/overlaid-time-series-chart'

describe('OverlaidTimeSeriesChart', () => {
  const mockAlgorithms: AlgorithmData[] = [
    {
      name: 'MILP',
      data: Array.from({ length: 24 }, (_, i) => 100 + i * 2),
      color: '#3b82f6'
    },
    {
      name: 'Rule-Based',
      data: Array.from({ length: 24 }, (_, i) => 110 + i * 1.5),
      color: '#10b981'
    }
  ]

  const mockHours = Array.from({ length: 24 }, (_, i) => i)

  it('renders without crashing', () => {
    const { container } = render(
      <OverlaidTimeSeriesChart 
        algorithms={mockAlgorithms} 
        hours={mockHours}
      />
    )
    expect(container).toBeTruthy()
  })

  it('displays chart container', () => {
    const { container } = render(
      <OverlaidTimeSeriesChart 
        algorithms={mockAlgorithms} 
        hours={mockHours}
      />
    )
    expect(container.querySelector('div')).toBeInTheDocument()
  })

  it('handles empty algorithms array', () => {
    const { container } = render(
      <OverlaidTimeSeriesChart 
        algorithms={[]} 
        hours={[]}
      />
    )
    expect(container).toBeTruthy()
  })

  it('renders with custom labels', () => {
    const { container } = render(
      <OverlaidTimeSeriesChart 
        algorithms={mockAlgorithms} 
        hours={mockHours}
        title="Cost Comparison"
        yAxisLabel="Cost (EUR)"
      />
    )
    expect(container.querySelector('div')).toBeInTheDocument()
  })

  it('handles single algorithm', () => {
    const { container } = render(
      <OverlaidTimeSeriesChart 
        algorithms={[mockAlgorithms[0]]} 
        hours={mockHours}
      />
    )
    expect(container.querySelector('div')).toBeInTheDocument()
  })

  it('shows new algorithms when comparison results change', () => {
    const { rerender, getByRole } = render(
      <OverlaidTimeSeriesChart algorithms={[mockAlgorithms[0]]} hours={mockHours} />,
    )

    rerender(
      <OverlaidTimeSeriesChart algorithms={[mockAlgorithms[1]]} hours={mockHours} />,
    )

    expect(getByRole('button', { name: /hide rule-based algorithm/i })).toBeInTheDocument()
  })
})
