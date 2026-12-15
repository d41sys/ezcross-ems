import { Suspense } from 'react'
import { type Metadata } from 'next'

import { BaselineDeltaImbalancePanel } from '@/components/kpi/baseline-delta-imbalance-panel'
import { BaselineDeltaSkeleton } from '@/components/kpi/baseline-delta-skeleton'

export const metadata: Metadata = {
  title: 'Baseline-Delta & Grid Limits | DigiRES',
  description:
    'Evaluate baseline-delta KPIs, committed-schedule BRP imbalance settlement, and time-varying grid connection / zero-export constraints.',
}

export default function BaselineDeltaPage() {
  return (
    <Suspense fallback={<BaselineDeltaSkeleton />}>
      <BaselineDeltaImbalancePanel />
    </Suspense>
  )
}
