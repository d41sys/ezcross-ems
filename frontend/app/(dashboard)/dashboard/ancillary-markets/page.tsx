import { Suspense } from 'react'
import type { Metadata } from 'next'

import { AncillaryMarketsLoading } from '@/components/ancillary-markets/ancillary-markets-loading'
import { AncillaryMarketsWorkbench } from '@/components/ancillary-markets/ancillary-markets-workbench'

export const metadata: Metadata = {
  title: 'Ancillary Markets & Portfolio Prequalification | DigiRES',
  description:
    'ENTSO-E multi-market BESS revenue stacking (FCR, aFRR, mFRR, DA, peak shaving) and aggregated DER firm-capacity prequalification.',
}

export default function AncillaryMarketsPage() {
  return (
    <Suspense fallback={<AncillaryMarketsLoading />}>
      <AncillaryMarketsWorkbench />
    </Suspense>
  )
}
