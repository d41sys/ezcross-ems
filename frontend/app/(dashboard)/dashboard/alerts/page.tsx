import { Suspense } from 'react'
import { type Metadata } from 'next'

import { AlertsClient } from '@/components/alerts/alerts-client'
import { AlertsSkeleton } from '@/components/alerts/alerts-skeleton'

export const metadata: Metadata = {
  title: 'Alerts & Data Quality | DigiRES',
  description:
    'Configure threshold alert rules wired to notifications and inspect continuous dataset data-quality scores.',
}

export default function AlertsPage() {
  return (
    <Suspense fallback={<AlertsSkeleton />}>
      <AlertsClient />
    </Suspense>
  )
}
