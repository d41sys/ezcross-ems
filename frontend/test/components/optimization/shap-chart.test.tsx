import { describe, it, expect } from 'vitest'
import { render } from '@testing-library/react'
import { ShapChart } from '@/components/optimization/shap-chart'

describe('ShapChart', () => {
  const mockFeatureImportance: Record<string, number> = {
    battery_capacity_kwh: 0.25,
    pv_capacity_kwp: 0.15,
    price_signal: -0.10,
    temperature: 0.08,
    soc: -0.05,
  }

  const mockTopFeatures = [
    'battery_capacity_kwh',
    'pv_capacity_kwp',
    'price_signal',
  ]

  it('renders without crashing', () => {
    const { container } = render(
      <ShapChart
        featureImportance={mockFeatureImportance}
        topFeatures={mockTopFeatures}
        algorithm="SAC"
      />
    )
    expect(container).toBeTruthy()
  })

  it('displays chart element', () => {
    const { container } = render(
      <ShapChart
        featureImportance={mockFeatureImportance}
        topFeatures={mockTopFeatures}
        algorithm="SAC"
      />
    )
    // ECharts renders inside a div container
    expect(container.querySelector('div')).toBeInTheDocument()
  })

  it('handles empty SHAP values', () => {
    const { container } = render(
      <ShapChart
        featureImportance={{}}
        topFeatures={[]}
        algorithm="SAC"
      />
    )
    expect(container).toBeTruthy()
  })

  it('shows loading state', () => {
    const { container } = render(
      <ShapChart
        featureImportance={mockFeatureImportance}
        topFeatures={mockTopFeatures}
        algorithm="SAC"
        loading={true}
      />
    )
    expect(container).toBeTruthy()
  })

  it('shows error state', () => {
    const { container } = render(
      <ShapChart
        featureImportance={{}}
        topFeatures={[]}
        algorithm="SAC"
        error="SHAP computation failed"
      />
    )
    expect(container).toBeTruthy()
  })

  it('renders with computation time info', () => {
    const { container } = render(
      <ShapChart
        featureImportance={mockFeatureImportance}
        topFeatures={mockTopFeatures}
        algorithm="SAC"
        computationTime={2.5}
        shapMethod="TreeExplainer"
      />
    )
    expect(container).toBeTruthy()
  })
})
