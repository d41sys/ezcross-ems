import { DashboardPageShell } from '@/components/layout'
import { PageHeader, SkeletonTable } from '@/components/ui'

export default function OptimizationAlgorithmsLoading() {
  return (
    <DashboardPageShell>
      <div className="flex flex-col gap-6">
        <PageHeader title="Optimization algorithms" loading />
        <SkeletonTable rows={4} columns={2} />
      </div>
    </DashboardPageShell>
  )
}
