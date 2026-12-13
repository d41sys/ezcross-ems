import { Suspense } from 'react'
import { type Metadata } from 'next'

import { ForecastVerificationLoading } from '@/components/forecast-verification/forecast-verification-loading'
import { ForecastVerificationWorkbench } from '@/components/forecast-verification/forecast-verification-workbench'

export const metadata: Metadata = {
  title: 'Forecast Verification & Conformalized MinT | DigiRES',
  description:
    'Evaluate multivariate probabilistic forecasts with Energy Score, Variogram Score, Kupiec/Christoffersen coverage backtests, Finite-Sample Modified Diebold-Mariano tests, and non-Gaussian conformalized MinT reconciliation.',
}

export default function ForecastVerificationPage() {
  return (
    <Suspense fallback={<ForecastVerificationLoading />}>
      <ForecastVerificationWorkbench />
    </Suspense>
  )
}
