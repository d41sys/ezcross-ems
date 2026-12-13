import { Suspense } from 'react'
import { type Metadata } from 'next'

import { FlexibilityLoading } from '@/components/flexibility/flexibility-loading'
import { FlexibilityWorkbench } from '@/components/flexibility/flexibility-workbench'

export const metadata: Metadata = {
  title: 'Flexibility Region & Market Offers | DigiRES',
  description:
    'Conservative Flexibility Region (KER4.2) and European 15-min MTU market-product flex offers across DA, ID, FCR, aFRR, mFRR, and congestion.',
}

export default function FlexibilityPage() {
  return (
    <Suspense fallback={<FlexibilityLoading />}>
      <FlexibilityWorkbench />
    </Suspense>
  )
}
