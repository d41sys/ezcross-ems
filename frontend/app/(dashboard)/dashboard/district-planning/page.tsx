import { Suspense } from 'react'
import type { Metadata } from 'next'

import { DistrictPlanningLoading } from '@/components/district-planning/district-planning-loading'
import { DistrictPlanningWorkbench } from '@/components/district-planning/district-planning-workbench'

export const metadata: Metadata = {
  title: 'District Planning | DigiRES',
  description:
    'Bankability (NPV/IRR/DSCR/Tornado), IEEE 1547 / EN 50549 microgrid outage resilience, and EU RED II/III LEC energy-sharing fairness.',
}

export default function DistrictPlanningPage() {
  return (
    <Suspense fallback={<DistrictPlanningLoading />}>
      <DistrictPlanningWorkbench />
    </Suspense>
  )
}
