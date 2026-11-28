import { DashboardPageShell } from '@/components/layout'
import { PageHeader, Skeleton, SkeletonChart, SkeletonTable } from '@/components/ui'

export default function Loading() {
  return (
    <DashboardPageShell role="status" aria-label="Loading run comparison">
      <PageHeader loading />
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        <Skeleton className="h-18 w-full rounded-lg" />
        <Skeleton className="h-18 w-full rounded-lg" />
        <Skeleton className="h-18 w-full rounded-lg" />
      </div>
      <SkeletonTable rows={6} columns={4} />
      <div className="grid gap-4 lg:grid-cols-3">
        <SkeletonChart />
        <SkeletonChart />
        <SkeletonChart />
      </div>
    </DashboardPageShell>
  )
}
