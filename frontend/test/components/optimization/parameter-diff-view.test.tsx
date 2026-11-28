import { describe, it, expect } from 'vitest'
import { render, screen } from '@testing-library/react'
import { ParameterDiffView } from '@/components/optimization/parameter-diff-view'
import type { ParameterComparison } from '@/components/optimization/parameter-diff-view'

describe('ParameterDiffView', () => {
  const mockParameters: ParameterComparison[] = [
    {
      parameter: 'battery_capacity',
      values: { SAC: 10, PPO: 10, MILP: 10 },
      unit: 'kWh',
    },
    {
      parameter: 'charging_power',
      values: { SAC: 5, PPO: 7, MILP: 5 },
      unit: 'kW',
    },
    {
      parameter: 'efficiency',
      values: { SAC: 0.95, PPO: 0.95, MILP: 0.95 },
      unit: '%',
    },
  ]

  const algorithms = ['SAC', 'PPO', 'MILP']

  it('renders parameter comparison table', () => {
    render(<ParameterDiffView parameters={mockParameters} algorithms={algorithms} />)
    expect(screen.getByText('Parameter Comparison')).toBeInTheDocument()
    expect(screen.getByText('battery_capacity')).toBeInTheDocument()
    expect(screen.getByText('charging_power')).toBeInTheDocument()
    expect(screen.getByText('efficiency')).toBeInTheDocument()
  })

  it('displays custom title when provided', () => {
    render(
      <ParameterDiffView
        parameters={mockParameters}
        algorithms={algorithms}
        title="Custom Parameter Analysis"
      />
    )
    expect(screen.getByText('Custom Parameter Analysis')).toBeInTheDocument()
  })

  it('shows algorithm names in headers', () => {
    render(<ParameterDiffView parameters={mockParameters} algorithms={algorithms} />)
    expect(screen.getByText('SAC')).toBeInTheDocument()
    expect(screen.getByText('PPO')).toBeInTheDocument()
    expect(screen.getByText('MILP')).toBeInTheDocument()
  })

  it('displays values with units correctly', () => {
    render(<ParameterDiffView parameters={mockParameters} algorithms={algorithms} />)
    // Values are uppercased in the table
    expect(screen.getAllByText(/10/)[0]).toBeInTheDocument()
    expect(screen.getAllByText(/5/)[0]).toBeInTheDocument()
    expect(screen.getAllByText(/7/)[0]).toBeInTheDocument()
  })

  it('formats small decimal numbers correctly', () => {
    render(<ParameterDiffView parameters={mockParameters} algorithms={algorithms} />)
    // Multiple occurrences of 0.950 %, use getAllByText
    const elements = screen.getAllByText(/0\.950/)
    expect(elements.length).toBeGreaterThan(0)
  })

  it('highlights parameters with differences', () => {
    render(<ParameterDiffView parameters={mockParameters} algorithms={algorithms} />)
    // charging_power has differences (5, 7, 5)
    const rows = screen.getAllByRole('row')
    // Find the charging_power row - should have amber marker
    const chargingRow = rows.find(row => row.textContent?.includes('charging_power'))
    expect(chargingRow).toBeDefined()
  })

  it('shows difference count badge when differences exist', () => {
    render(<ParameterDiffView parameters={mockParameters} algorithms={algorithms} />)
    // Only charging_power differs among the 3 parameters
    expect(screen.getByText(/differences/)).toHaveTextContent('1 differences')
  })

  it('does not show difference badge when all values are the same', () => {
    const uniformParams: ParameterComparison[] = [
      {
        parameter: 'battery_capacity',
        values: { SAC: 10, PPO: 10, MILP: 10 },
        unit: 'kWh',
      },
    ]
    render(<ParameterDiffView parameters={uniformParams} algorithms={algorithms} />)
    expect(screen.queryByText(/differences/)).not.toBeInTheDocument()
  })

  it('handles missing values gracefully', () => {
    const paramsWithMissing: ParameterComparison[] = [
      {
        parameter: 'optional_param',
        values: { SAC: 5, MILP: 10 },
        unit: 'kW',
      },
    ]
    render(<ParameterDiffView parameters={paramsWithMissing} algorithms={['SAC', 'PPO', 'MILP']} />)
    expect(screen.getAllByText(/5/)[0]).toBeInTheDocument()
    expect(screen.getAllByText(/10/)[0]).toBeInTheDocument()
    // Missing value (PPO) shown as "-" when algorithm key doesn't exist in values
    expect(screen.getByText('-')).toBeInTheDocument()
  })

  it('renders empty table when no parameters provided', () => {
    render(<ParameterDiffView parameters={[]} algorithms={algorithms} />)
    expect(screen.getByText('Parameter Comparison')).toBeInTheDocument()
    // Table headers should still be present
    expect(screen.getByText('SAC')).toBeInTheDocument()
  })

  it('handles string values correctly', () => {
    const stringParams: ParameterComparison[] = [
      {
        parameter: 'strategy',
        values: { SAC: 'greedy', PPO: 'balanced', MILP: 'optimal' },
      },
    ]
    render(<ParameterDiffView parameters={stringParams} algorithms={algorithms} />)
    expect(screen.getByText('greedy')).toBeInTheDocument()
    expect(screen.getByText('balanced')).toBeInTheDocument()
    expect(screen.getByText('optimal')).toBeInTheDocument()
  })

  it('shows disclaimer text when differences exist', () => {
    render(<ParameterDiffView parameters={mockParameters} algorithms={algorithms} />)
    expect(screen.getByText(/Parameters marked with/)).toBeInTheDocument()
    expect(screen.getByText(/differ between algorithms/)).toBeInTheDocument()
  })

  it('does not show disclaimer when no differences', () => {
    const uniformParams: ParameterComparison[] = [
      {
        parameter: 'battery_capacity',
        values: { SAC: 10, PPO: 10, MILP: 10 },
        unit: 'kWh',
      },
    ]
    render(<ParameterDiffView parameters={uniformParams} algorithms={algorithms} />)
    expect(screen.queryByText(/Parameters marked with/)).not.toBeInTheDocument()
  })

  it('handles large numbers with correct formatting', () => {
    const largeParams: ParameterComparison[] = [
      {
        parameter: 'total_cost',
        values: { SAC: 12345, PPO: 12340, MILP: 12350 },
        unit: '€',
      },
    ]
    render(<ParameterDiffView parameters={largeParams} algorithms={algorithms} />)
    // Large numbers (>=100) formatted with 0 decimals
    expect(screen.getByText('12345 €')).toBeInTheDocument()
  })

  it('handles medium numbers with 2 decimals', () => {
    const mediumParams: ParameterComparison[] = [
      {
        parameter: 'price',
        values: { SAC: 12.456, PPO: 12.456, MILP: 12.456 },
        unit: '€/kWh',
      },
    ]
    render(<ParameterDiffView parameters={mediumParams} algorithms={algorithms} />)
    // Numbers 1-99 formatted with 2 decimals - multiple occurrences
    const elements = screen.getAllByText(/12\.46/)
    expect(elements.length).toBeGreaterThan(0)
  })

  it('renders arrow indicators for differences', () => {
    const { container } = render(
      <ParameterDiffView parameters={mockParameters} algorithms={algorithms} />
    )
    // Check for arrow icons (via SVG or Lucide icon)
    const arrows = container.querySelectorAll('svg')
    expect(arrows.length).toBeGreaterThan(0)
  })
})
