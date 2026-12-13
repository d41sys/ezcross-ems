'use client'

import { DashboardPageShell } from '@/components/layout'
import { Skeleton, SkeletonCard, SkeletonChart, SkeletonStat } from '@/components/ui'

export function CleanEnergyComplianceLoading() {
  return (
    <DashboardPageShell>
      <div className="flex flex-col gap-6">
        <div className="flex flex-col gap-2">
          <Skeleton className="h-4 w-44" />
          <Skeleton className="h-8 w-96 max-w-full" />
          <Skeleton className="h-4 w-[32rem] max-w-full" />
        </div>

        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
          <SkeletonStat />
          <SkeletonStat />
          <SkeletonStat />
          <SkeletonStat />
        </div>

        <Skeleton className="h-10 w-96 max-w-full" />

        <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
          <SkeletonChart />
          <SkeletonCard />
        </div>
      </div>
    </DashboardPageShell>
  )
}
