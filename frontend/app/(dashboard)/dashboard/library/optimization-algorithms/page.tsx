import type { Metadata } from 'next'
import { AlgorithmCatalog } from '@/components/library/algorithm-catalog'

export const metadata: Metadata = {
  title: 'Optimization algorithms | DigiRES',
  description: 'The optimization algorithms each engine offers.',
}

export default function OptimizationAlgorithmsPage() {
  return (
    <div className="look-grid min-h-full bg-(--surface-canvas) p-2.5">
      <div className="flex w-full flex-col gap-3">
        <AlgorithmCatalog
          service="optimisation"
          title="Optimization algorithms"
          description="The algorithms each engine offers for optimization runs."
          start={{ href: '/optimization/new', label: 'New optimization run' }}
        />
      </div>
    </div>
  )
}
