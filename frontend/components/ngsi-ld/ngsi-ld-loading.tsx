import { DashboardPageShell } from '@/components/layout'
import { Skeleton, SkeletonCard } from '@/components/ui'

export function NgsiLdLoading() {
  return (
    <DashboardPageShell>
      <div className="space-y-6">
        <div className="space-y-2">
          <Skeleton className="h-7 w-72" />
          <Skeleton className="h-4 w-96" />
        </div>
        <Skeleton className="h-10 w-80" />
        <div className="grid gap-4 md:grid-cols-2">
          <SkeletonCard />
          <SkeletonCard />
        </div>
      </div>
    </DashboardPageShell>
  )
}
