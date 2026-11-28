import { Suspense } from 'react'
import { type Metadata } from 'next'

import { ActivityClient } from '@/components/dashboard/activity-client'
import { ActivitySkeleton } from '@/components/dashboard/dashboard-skeleton'

export const metadata: Metadata = {
  title: 'Activity | DigiRES',
  description: 'Change log of environments, simulations, forecasts, optimisations, schedules and datasets.',
}

export default function ActivityPage() {
  // ActivityClient reads its filters from the URL (useSearchParams).
  return (
    <Suspense fallback={<ActivitySkeleton />}>
      <ActivityClient />
    </Suspense>
  )
}
