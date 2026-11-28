import { describe, it, expect } from 'vitest'
import { render } from '@testing-library/react'
import { ParetoFrontierPlot } from '@/components/optimization/pareto-frontier-plot'
import type { ParetoPoint } from '@/components/optimization/pareto-frontier-plot'

describe('ParetoFrontierPlot', () => {
  const mockPoints: ParetoPoint[] = [
    { algorithm: 'MILP', cost_eur: 100, runtime_s: 5.0, emissions_kg: 500, is_dominated: false },
    { algorithm: 'Rule-Based', cost_eur: 110, runtime_s: 0.5, emissions_kg: 450, is_dominated: false },
    { algorithm: 'MPC', cost_eur: 120, runtime_s: 2.0, emissions_kg: 520, is_dominated: true }
  ]

  it('renders without crashing', () => {
    const { container } = render(<ParetoFrontierPlot points={mockPoints} />)
    expect(container).toBeTruthy()
  })

  it('displays chart container', () => {
    const { container } = render(<ParetoFrontierPlot points={mockPoints} />)
    expect(container.querySelector('div')).toBeInTheDocument()
  })

  it('handles empty points array', () => {
    const { container } = render(<ParetoFrontierPlot points={[]} />)
    expect(container).toBeTruthy()
  })

  it('renders with custom metrics', () => {
    const { container } = render(
      <ParetoFrontierPlot 
        points={mockPoints} 
        xMetric="runtime_s"
        yMetric="cost_eur"
      />
    )
    expect(container.querySelector('div')).toBeInTheDocument()
  })

  it('renders with custom title', () => {
    const { container } = render(
      <ParetoFrontierPlot 
        points={mockPoints} 
        title="Cost vs Runtime"
      />
    )
    expect(container).toBeTruthy()
  })
})
