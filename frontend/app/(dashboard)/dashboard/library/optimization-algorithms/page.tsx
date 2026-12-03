import type { Metadata } from 'next'
import { DashboardPageShell } from '@/components/layout'
import { AlgorithmCatalog } from '@/components/library/algorithm-catalog'

export const metadata: Metadata = {
  title: 'Optimization algorithms | DigiRES',
  description: 'The optimization algorithms each engine offers.',
}

export default function OptimizationAlgorithmsPage() {
  return (
    <DashboardPageShell>
      <AlgorithmCatalog
        service="optimisation"
        title="Optimization algorithms"
        description="The algorithms each engine offers for optimization runs."
        start={{ href: '/optimization/new', label: 'New optimization run' }}
      />
    </DashboardPageShell>
  )
}
