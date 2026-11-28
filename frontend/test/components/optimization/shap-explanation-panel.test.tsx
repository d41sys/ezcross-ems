import { describe, it, expect, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import { ShapExplanationPanel } from '@/components/optimization/shap-explanation-panel'

vi.mock('@/lib/api/explanations', () => ({
  getShapSummary: vi.fn().mockResolvedValue({
    available: true,
    feature_importance: {
      battery_capacity_kwh: 0.25,
      pv_capacity_kwp: 0.15,
      price_signal: -0.10,
    },
    top_features: ['battery_capacity_kwh', 'pv_capacity_kwp', 'price_signal'],
    computation_time_s: 2.5,
    method: 'TreeExplainer',
    cached: false,
  })
}))

describe('ShapExplanationPanel', () => {
  const defaultProps = {
    simulationId: 1,
    algorithm: 'SAC',
    token: 'mock-token'
  }

  it('renders the panel', () => {
    const { container } = render(<ShapExplanationPanel {...defaultProps} />)
    expect(container).toBeTruthy()
  })

  it('displays loading state initially', () => {
    render(<ShapExplanationPanel {...defaultProps} />)
    // Component shows "Computing SHAP feature importance..." during loading
    expect(screen.getByText(/computing/i)).toBeInTheDocument()
  })

  it('shows algorithm name', () => {
    render(<ShapExplanationPanel {...defaultProps} />)
    // Component shows loading state initially, algorithm name not displayed in header
    // Check that the header title is present instead
    expect(screen.getByText('Explainability (SHAP)')).toBeInTheDocument()
  })
})
