'use client'

import { DashboardPageShell } from '@/components/layout'
import { PageHeader, SkeletonCard, SkeletonChart, SkeletonTable } from '@/components/ui'

const LOADING_STATS = [
  { label: 'Peak upward flex', value: '—' },
  { label: 'Peak downward flex', value: '—' },
  { label: 'Flex energy headroom', value: '—' },
  { label: 'Eligible products', value: '—' },
  { label: 'Estimated value', value: '—' },
]

export function FlexibilityLoading() {
  return (
    <DashboardPageShell role="status" aria-label="Loading flexibility workbench" aria-busy="true">
      <PageHeader
        eyebrow="KER4.2 · European 15-min MTU"
        title="Flexibility Region & Market Offers"
        description="Computing conservative flexibility envelopes and European market product eligibility."
        stats={LOADING_STATS}
        loading
      />
      <SkeletonCard />
      <SkeletonChart />
      <SkeletonTable rows={6} columns={6} />
    </DashboardPageShell>
  )
}
