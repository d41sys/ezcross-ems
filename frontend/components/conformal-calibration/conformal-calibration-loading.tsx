import { DashboardPageShell } from '@/components/layout'
import { PageHeader, Skeleton, SkeletonCard, SkeletonChart } from '@/components/ui'

export function ConformalCalibrationLoading() {
  return (
    <DashboardPageShell
      header={
        <PageHeader
          title="Conformal Calibration & UQ Studio"
          description="Online drift-adaptive conformal intervals (ACI / EnbPI), regime-shift stress testing, and coherent hierarchical forecast reconciliation."
        />
      }
    >
      <div className="flex gap-2 border-b border-(--border-subtle) pb-2">
        <Skeleton className="h-8 w-40" />
        <Skeleton className="h-8 w-44" />
        <Skeleton className="h-8 w-48" />
      </div>
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <SkeletonCard />
        <SkeletonCard />
        <SkeletonCard />
        <SkeletonCard />
      </div>
      <SkeletonChart />
    </DashboardPageShell>
  )
}
