import { DashboardPageShell } from '@/components/layout'
import { Skeleton, SkeletonCard, SkeletonChart, SkeletonStat } from '@/components/ui'

export function GridCodeVvoLoading() {
  return (
    <DashboardPageShell>
      <div className="flex flex-col gap-6">
        <div className="flex flex-col gap-2">
          <Skeleton className="h-4 w-36" />
          <Skeleton className="h-8 w-80" />
          <Skeleton className="h-4 w-full max-w-2xl" />
        </div>
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          <SkeletonStat />
          <SkeletonStat />
          <SkeletonStat />
          <SkeletonStat />
        </div>
        <SkeletonCard />
        <SkeletonChart />
      </div>
    </DashboardPageShell>
  )
}
