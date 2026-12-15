import { Suspense } from 'react'
import { type Metadata } from 'next'

import { P2xHydrogenLoading } from '@/components/p2x-hydrogen/p2x-hydrogen-loading'
import { P2xHydrogenWorkbench } from '@/components/p2x-hydrogen/p2x-hydrogen-workbench'

export const metadata: Metadata = {
  title: 'P2X & Hydrogen | DigiRES',
  description:
    'EU RFNBO green hydrogen value chain, ISO 6976 gas-grid blending with Sabatier methanation and linepack, and SAE J2601 refueling station workbench.',
}

export default function P2xHydrogenPage() {
  return (
    <Suspense fallback={<P2xHydrogenLoading />}>
      <P2xHydrogenWorkbench />
    </Suspense>
  )
}
