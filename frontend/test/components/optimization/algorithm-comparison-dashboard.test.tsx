import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import { AlgorithmComparisonDashboard } from '@/components/optimization/algorithm-comparison-dashboard'

// Mock next-auth
vi.mock('next-auth/react', () => ({
  useSession: () => ({
    data: {
      user: {
        accessToken: 'mock-token',
      },
    },
    status: 'authenticated',
  }),
}))

// Mock the API
const mockCompareAlgorithms = vi.fn()
vi.mock('@/lib/api/algorithm-comparison', () => ({
  compareAlgorithms: (...args: unknown[]) => mockCompareAlgorithms(...args),
}))

describe('AlgorithmComparisonDashboard', () => {
  const defaultProps = {
    simulationId: 1,
    availableAlgorithms: ['rule_based', 'milp', 'sac', 'ppo', 'qmix'],
  }

  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('renders the dashboard', () => {
    render(<AlgorithmComparisonDashboard {...defaultProps} />)
    expect(screen.getByText(/select algorithms/i)).toBeInTheDocument()
  })

  it('displays available algorithms', () => {
    render(<AlgorithmComparisonDashboard {...defaultProps} />)
    expect(screen.getByText(/rule based/i)).toBeInTheDocument()
    expect(screen.getByText(/milp/i)).toBeInTheDocument()
    expect(screen.getByText(/sac/i)).toBeInTheDocument()
  })

  it('shows run comparison button', () => {
    render(<AlgorithmComparisonDashboard {...defaultProps} />)
    expect(screen.getByRole('button', { name: /run comparison/i })).toBeInTheDocument()
  })

  it('displays selected count', () => {
    render(<AlgorithmComparisonDashboard {...defaultProps} />)
    // Default selection is 3 algorithms
    expect(screen.getByText(/selected/i)).toHaveTextContent('3 selected')
  })

  it('renders without crashing with empty algorithms', () => {
    render(<AlgorithmComparisonDashboard simulationId={1} availableAlgorithms={[]} />)
    expect(screen.getByText(/select algorithms/i)).toBeInTheDocument()
  })

  it('shows export buttons after comparison completes', async () => {
    mockCompareAlgorithms.mockResolvedValueOnce({
      algorithms: [
        {
          name: 'rule_based',
          cost_eur: 45.5,
          solve_time_s: 0.01,
          violations: 0,
          status: 'completed',
          metadata: { hourly_cost_eur: [1, 2, 3] },
        },
        {
          name: 'sac',
          cost_eur: 42.1,
          solve_time_s: 0.05,
          violations: 0,
          status: 'completed',
          metadata: { hourly_cost_eur: [0.9, 1.8, 2.7] },
        },
      ],
      problem_summary: {
        horizon_hours: 3,
        num_assets: 2,
        grid_limit_kw: 10,
      },
    })

    render(<AlgorithmComparisonDashboard {...defaultProps} />)
    const runButton = screen.getByRole('button', { name: /run comparison/i })
    fireEvent.click(runButton)

    await waitFor(() => {
      expect(screen.getByText(/export csv/i)).toBeInTheDocument()
    })
    expect(screen.getByRole('button', { name: /export chart png/i })).toBeInTheDocument()
  })
})
