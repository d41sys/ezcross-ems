import { describe, it, expect, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import {
  LazyParetoFrontierPlot,
  LazyDispatchHeatmap,
  LazyOverlaidTimeSeriesChart,
  LazyShapChart,
  LazyShapExplanationPanel,
} from '@/components/optimization/lazy-visualization'

// The real chart modules pull in heavy chart libraries; stub them so the test
// exercises only the lazy-loading behaviour and stays fast under CI load.
vi.mock('@/components/optimization/pareto-frontier-plot', () => ({
  ParetoFrontierPlot: () => <div data-testid="loaded-pareto" />,
}))
vi.mock('@/components/optimization/dispatch-heatmap', () => ({
  DispatchHeatmap: () => <div data-testid="loaded-heatmap" />,
}))
vi.mock('@/components/optimization/overlaid-time-series-chart', () => ({
  OverlaidTimeSeriesChart: () => <div data-testid="loaded-overlaid" />,
}))
vi.mock('@/components/optimization/shap-chart', () => ({
  ShapChart: () => <div data-testid="loaded-shap-chart" />,
}))
vi.mock('@/components/optimization/shap-explanation-panel', () => ({
  ShapExplanationPanel: () => <div data-testid="loaded-shap-panel" />,
}))

const cases = [
  ['LazyParetoFrontierPlot', LazyParetoFrontierPlot, 'Pareto frontier', 'loaded-pareto'],
  ['LazyDispatchHeatmap', LazyDispatchHeatmap, 'Dispatch schedule', 'loaded-heatmap'],
  ['LazyOverlaidTimeSeriesChart', LazyOverlaidTimeSeriesChart, 'Algorithm comparison', 'loaded-overlaid'],
  ['LazyShapChart', LazyShapChart, 'SHAP explanations', 'loaded-shap-chart'],
  ['LazyShapExplanationPanel', LazyShapExplanationPanel, 'Explanations', 'loaded-shap-panel'],
] as const

describe('LazyVisualization', () => {
  it.each(cases)(
    '%s shows its titled loading card, then swaps in the loaded chart',
    async (_name, Lazy, title, loadedTestId) => {
      // Props are irrelevant: the real chart is stubbed above.
      const Component = Lazy as unknown as React.ComponentType
      render(<Component />)

      expect(screen.getByText(title)).toBeInTheDocument()
      expect(screen.queryByTestId(loadedTestId)).not.toBeInTheDocument()

      expect(await screen.findByTestId(loadedTestId)).toBeInTheDocument()
    }
  )
})
