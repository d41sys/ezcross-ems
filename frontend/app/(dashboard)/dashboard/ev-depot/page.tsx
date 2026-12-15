import { Suspense } from 'react'
import { type Metadata } from 'next'

import { EvDepotLoading } from '@/components/ev-depot/ev-depot-loading'
import { EvDepotWorkbench } from '@/components/ev-depot/ev-depot-workbench'

export const metadata: Metadata = {
  title: 'EV Fleet Depot & AFIR Booster | DigiRES',
  description:
    'Smart EV fleet depot V1G/V2G scheduling under transformer limits and EU AFIR (2023/1804) charging hub BESS booster sizing.',
}

export default function EvDepotPage() {
  return (
    <Suspense fallback={<EvDepotLoading />}>
      <EvDepotWorkbench />
    </Suspense>
  )
}
