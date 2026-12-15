import { Suspense } from 'react'
import type { Metadata } from 'next'

import { StochasticStabilityLoading } from '@/components/stochastic-stability/stochastic-stability-loading'
import { StochasticStabilityWorkbench } from '@/components/stochastic-stability/stochastic-stability-workbench'

export const metadata: Metadata = {
  title: 'Stochastic & Stability | DigiRES',
  description:
    'Two-stage stochastic CVaR/VSS/EVPI dispatch, Grid-Forming BESS RfG 2.0 stability co-valuation, and EU Core FBMC 70% MinRAM coupling.',
}

export default function StochasticStabilityPage() {
  return (
    <Suspense fallback={<StochasticStabilityLoading />}>
      <StochasticStabilityWorkbench />
    </Suspense>
  )
}
