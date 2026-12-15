import { Suspense } from 'react'
import { type Metadata } from 'next'

import { AgriBipvDesalinationLoading } from '@/components/agri-bipv-desalination/agri-bipv-desalination-loading'
import { AgriBipvDesalinationWorkbench } from '@/components/agri-bipv-desalination/agri-bipv-desalination-workbench'

export const metadata: Metadata = {
  title: 'Agri, BIPV & Desalination | DigiRES',
  description:
    'Co-optimization studio for bifacial agrivoltaics, vertical BIPV facades with electrochromic smart glazing, and SWRO desalination demand response.',
}

export default function AgriBipvDesalinationPage() {
  return (
    <Suspense fallback={<AgriBipvDesalinationLoading />}>
      <AgriBipvDesalinationWorkbench />
    </Suspense>
  )
}
