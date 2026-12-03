import { DashboardPageShell } from '@/components/layout'
import { PageHeader, SkeletonTable } from '@/components/ui'

export default function ForecastingAlgorithmsLoading() {
  return (
    <DashboardPageShell>
      <div className="flex flex-col gap-6">
        <PageHeader title="Forecasting algorithms" loading />
        <SkeletonTable rows={4} columns={2} />
      </div>
    </DashboardPageShell>
  )
}
