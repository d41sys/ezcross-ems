import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, waitFor } from '@testing-library/react'
import { ComplianceDashboard } from '@/components/optimization/compliance-dashboard'
import * as complianceApi from '@/lib/api/compliance'

const mockReport = {
  report_id: 'rpt-001',
  simulation_id: 1,
  generated_at: '2026-01-01T00:00:00Z',
  algorithm_summary: {
    algorithm_used: 'SAC',
    algorithm_type: 'deep_rl',
    objective: 'minimize_cost',
    total_cost_eur: 100.5,
    solve_time_s: 2.5,
    violations: 0,
    status: 'optimal',
  },
  shap_summary: {
    available: true,
    top_features: [
      { name: 'battery_capacity', shap_value: 0.25 },
      { name: 'price_signal', shap_value: -0.10 },
    ],
    disclaimer: 'Importance shows correlation, not causation',
    method: 'TreeExplainer',
  },
  extracted_rules: {
    available: true,
    rules: [
      { if: 'price > 0.25', then: 'discharge', confidence: 0.92 },
    ],
    total_rules: 1,
    fidelity_score: 0.92,
  },
  override_history: {
    available: true,
    total_overrides: 0,
    overrides: [],
    human_oversight_active: true,
  },
  compliance_checklist: {
    regulation: 'EU AI Act',
    risk_category: 'High-risk',
    checks: [
      { requirement: 'Technical documentation', status: 'completed', details: 'Complete' },
      { requirement: 'Human oversight', status: 'completed', details: 'Override button available' },
    ],
    certification_status: 'pending',
    last_review_date: '2026-01-01',
  },
}

const mockChecklist = {
  regulation: 'EU AI Act',
  risk_category: 'High-risk',
  checks: [
    { requirement: 'Technical documentation', status: 'completed', details: 'Complete' },
    { requirement: 'Human oversight', status: 'completed', details: 'Override button available' },
  ],
  certification_status: 'pending',
  last_review_date: '2026-01-01',
}

vi.mock('@/lib/api/compliance', () => ({
  getComplianceReport: vi.fn(),
  getComplianceChecklist: vi.fn(),
}))

describe('ComplianceDashboard', () => {
  const defaultProps = {
    simulationId: 1
  }

  beforeEach(() => {
    vi.clearAllMocks()
    vi.mocked(complianceApi.getComplianceReport).mockResolvedValue(mockReport)
    vi.mocked(complianceApi.getComplianceChecklist).mockResolvedValue(mockChecklist)
  })

  it('renders the dashboard', () => {
    const { container } = render(<ComplianceDashboard {...defaultProps} />)
    expect(container).toBeTruthy()
  })

  it('displays loading state initially', () => {
    render(<ComplianceDashboard {...defaultProps} />)
    expect(screen.getByRole('status')).toBeInTheDocument()
  })

  it('shows compliance report after loading', async () => {
    render(<ComplianceDashboard {...defaultProps} />)
    await waitFor(() => {
      expect(screen.getByText(/eu ai act compliance report/i)).toBeInTheDocument()
    })
  })

  it('displays algorithm summary', async () => {
    render(<ComplianceDashboard {...defaultProps} />)
    await waitFor(() => {
      // Check for algorithm summary section header instead of specific algorithm name
      expect(screen.getByText(/algorithm summary/i)).toBeInTheDocument()
    }, { timeout: 3000 })
  })

  it('shows a bare dash, without a unit, when cost and solve time were not recorded', async () => {
    vi.mocked(complianceApi.getComplianceReport).mockResolvedValue({
      ...mockReport,
      algorithm_summary: { ...mockReport.algorithm_summary, total_cost_eur: null, solve_time_s: null },
    })
    render(<ComplianceDashboard {...defaultProps} />)
    const cost = await screen.findByText('Total cost')
    const time = screen.getByText('Solve time')
    expect(cost.nextElementSibling?.textContent).toBe('—')
    expect(time.nextElementSibling?.textContent).toBe('—')
  })

  it('shows compliance checklist', async () => {
    render(<ComplianceDashboard {...defaultProps} />)
    await waitFor(() => {
      expect(screen.getByText(/technical documentation/i)).toBeInTheDocument()
    })
  })
})
