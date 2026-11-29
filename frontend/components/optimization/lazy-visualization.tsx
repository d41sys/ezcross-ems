'use client'

import dynamic from 'next/dynamic'
import { ChartCard } from '@/components/ui'

const LoadingFallback = ({ title }: { title: string }) => <ChartCard title={title} loading height={300} />

// Lazy load heavy visualization components
export const LazyParetoFrontierPlot = dynamic(
  () => import('./pareto-frontier-plot').then((mod) => ({ default: mod.ParetoFrontierPlot })),
  {
    loading: () => <LoadingFallback title="Pareto frontier" />,
    ssr: false,
  }
)

export const LazyDispatchHeatmap = dynamic(
  () => import('./dispatch-heatmap').then((mod) => ({ default: mod.DispatchHeatmap })),
  {
    loading: () => <LoadingFallback title="Dispatch schedule" />,
    ssr: false,
  }
)

export const LazyOverlaidTimeSeriesChart = dynamic(
  () => import('./overlaid-time-series-chart').then((mod) => ({ default: mod.OverlaidTimeSeriesChart })),
  {
    loading: () => <LoadingFallback title="Algorithm comparison" />,
    ssr: false,
  }
)

export const LazyShapChart = dynamic(
  () => import('./shap-chart').then((mod) => ({ default: mod.ShapChart })),
  {
    loading: () => <LoadingFallback title="SHAP explanations" />,
    ssr: false,
  }
)

export const LazyShapExplanationPanel = dynamic(
  () => import('./shap-explanation-panel').then((mod) => ({ default: mod.ShapExplanationPanel })),
  {
    loading: () => <LoadingFallback title="Explanations" />,
    ssr: false,
  }
)
