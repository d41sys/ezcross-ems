import type { Metadata } from 'next'
import { DashboardPageShell } from '@/components/layout'
import { AlgorithmCatalog } from '@/components/library/algorithm-catalog'

export const metadata: Metadata = {
  title: 'Forecasting algorithms | DigiRES',
  description: 'The forecasting algorithms each engine offers.',
}

export default function ForecastingAlgorithmsPage() {
  return (
    <DashboardPageShell>
      <AlgorithmCatalog
        service="forecasting"
        title="Forecasting algorithms"
        description="The algorithms each engine offers for forecast runs."
        start={{ href: '/forecasting/new', label: 'New forecast' }}
      />
    </DashboardPageShell>
  )
}
