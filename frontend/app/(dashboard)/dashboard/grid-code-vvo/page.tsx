import { Suspense } from 'react'
import { type Metadata } from 'next'

import { GridCodeVvoLoading } from '@/components/grid-code-vvo/grid-code-vvo-loading'
import { GridCodeVvoWorkbench } from '@/components/grid-code-vvo/grid-code-vvo-workbench'

export const metadata: Metadata = {
  title: 'Grid Code & VVO | DigiRES',
  description:
    'Unbalanced 3-phase 4-wire LV active hosting, discrete OLTC Volt-Var optimization, and EN 50549-1 / EN 50160 / IEC 60076-7 grid-code compliance workbench.',
}

export default function GridCodeVvoPage() {
  return (
    <Suspense fallback={<GridCodeVvoLoading />}>
      <GridCodeVvoWorkbench />
    </Suspense>
  )
}
