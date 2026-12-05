import type { Metadata } from 'next'
import { AlgorithmCatalog } from '@/components/library/algorithm-catalog'

export const metadata: Metadata = {
  title: 'Forecasting algorithms | DigiRES',
  description: 'The forecasting algorithms each engine offers.',
}

export default function ForecastingAlgorithmsPage() {
  return (
    <div className="look-grid min-h-full bg-(--surface-canvas) p-2.5">
      <div className="flex w-full flex-col gap-3">
        <AlgorithmCatalog
          service="forecasting"
          title="Forecasting algorithms"
          description="The algorithms each engine offers for forecast runs."
          start={{ href: '/forecasting/new', label: 'New forecast' }}
        />
      </div>
    </div>
  )
}
