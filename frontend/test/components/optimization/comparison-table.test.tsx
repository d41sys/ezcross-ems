import { describe, it, expect } from 'vitest'
import { fireEvent, render, screen, within } from '@testing-library/react'
import { ComparisonTable } from '@/components/optimization/comparison-table'
import type { AlgorithmResult } from '@/lib/api/algorithm-comparison'

describe('ComparisonTable', () => {
  const mockResults: AlgorithmResult[] = [
    {
      name: 'MILP',
      status: 'optimal',
      solve_time_s: 1.2,
      cost_eur: 100.5,
      grid_import_kwh: 50.0,
      grid_export_kwh: 10.0,
      self_consumption_pct: 75.0,
      self_sufficiency_pct: 65.0,
      peak_import_kw: 2.5,
      violations: 0,
      rank: 1,
      error: null,
      metadata: {},
    },
    {
      name: 'Rule-Based',
      status: 'feasible',
      solve_time_s: 0.1,
      cost_eur: 110.0,
      grid_import_kwh: 55.0,
      grid_export_kwh: 8.0,
      self_consumption_pct: 70.0,
      self_sufficiency_pct: 60.0,
      peak_import_kw: 3.0,
      violations: 1,
      rank: 2,
      error: null,
      metadata: {},
    }
  ]

  it('renders all algorithm rows', () => {
    render(<ComparisonTable results={mockResults} />)
    expect(screen.getByText('MILP')).toBeInTheDocument()
    expect(screen.getByText('Rule-Based')).toBeInTheDocument()
  })

  it('displays cost values correctly', () => {
    render(<ComparisonTable results={mockResults} />)
    expect(screen.getByText(/100\.50/)).toBeInTheDocument()
    expect(screen.getByText(/110\.00/)).toBeInTheDocument()
  })

  it('displays runtime values', () => {
    render(<ComparisonTable results={mockResults} />)
    expect(screen.getByText(/1\.20s/)).toBeInTheDocument()
    expect(screen.getByText(/0\.10s/)).toBeInTheDocument()
  })

  it('handles empty results gracefully', () => {
    render(<ComparisonTable results={[]} />)
    expect(screen.getByText(/No results to display/)).toBeInTheDocument()
  })

  it('displays status for each algorithm', () => {
    render(<ComparisonTable results={mockResults} />)
    expect(screen.getByText('Optimal')).toBeInTheDocument()
    expect(screen.getByText('Feasible')).toBeInTheDocument()
  })

  it('displays rank column when showRank is true', () => {
    render(<ComparisonTable results={mockResults} showRank={true} />)
    expect(screen.getByText('Rank')).toBeInTheDocument()
  })

  it('hides rank column when showRank is false', () => {
    render(<ComparisonTable results={mockResults} showRank={false} />)
    expect(screen.queryByText('Rank')).not.toBeInTheDocument()
  })

  it('pins Rule-Based by default, shows Δ vs baseline for MILP, and allows switching baseline', () => {
    render(<ComparisonTable results={mockResults} />)

    expect(screen.getByText('Δ vs baseline')).toBeInTheDocument()
    const ruleBasedRow = screen.getByText('Rule-Based').closest('tr')
    expect(ruleBasedRow).not.toBeNull()
    expect(within(ruleBasedRow!).getByText('Baseline')).toBeInTheDocument()

    const milpDelta = screen.getByTestId('cost-delta-MILP')
    expect(milpDelta).toHaveTextContent('−€9.50 (−8.6%)')

    fireEvent.click(screen.getByRole('button', { name: /Set baseline: MILP/i }))

    const milpRow = screen.getByText('MILP').closest('tr')
    expect(milpRow).not.toBeNull()
    expect(within(milpRow!).getByText('Baseline')).toBeInTheDocument()

    const ruleBasedDelta = screen.getByTestId('cost-delta-Rule-Based')
    expect(ruleBasedDelta).toHaveTextContent('+€9.50 (+9.5%)')
  })

  it('falls back to the first finite-cost algorithm and guards zero baseline cost', () => {
    const zeroBaseResults: AlgorithmResult[] = [
      { ...mockResults[0], name: 'Heuristic', cost_eur: 0 },
      { ...mockResults[1], name: 'MPC', cost_eur: 15.5 },
    ]
    render(<ComparisonTable results={zeroBaseResults} />)

    const heuristicRow = screen.getByText('Heuristic').closest('tr')
    expect(within(heuristicRow!).getByText('Baseline')).toBeInTheDocument()

    const mpcDelta = screen.getByTestId('cost-delta-MPC')
    expect(mpcDelta).toHaveTextContent('+€15.50')
    expect(mpcDelta.textContent).not.toMatch(/Infinity|NaN/)
  })
})
