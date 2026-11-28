import { DashboardPageShell } from '@/components/layout'
import { Card, PageHeader, Skeleton, SkeletonChart, SkeletonTable } from '@/components/ui'

/** Mirrors a run's result: back header, result tabs, one card of key figures, the chart and the data table. */
export default function Loading() {
  return (
    <DashboardPageShell role="status" aria-label="Loading forecast run" aria-busy="true">
      <PageHeader loading back={{ href: '/forecasting', label: 'Forecasting' }} actions={<Skeleton variant="pill" className="h-9 w-32" />} />
      <Skeleton className="h-9 w-64" />
      <Card className="grid grid-cols-2 gap-px overflow-hidden bg-(--border-subtle) sm:grid-cols-3 lg:grid-cols-5">
        {Array.from({ length: 5 }, (_, i) => (
          <Skeleton key={i} className="h-28 rounded-none" />
        ))}
      </Card>
      <SkeletonChart />
      <SkeletonTable rows={6} columns={6} />
    </DashboardPageShell>
  )
}
