import { DashboardPageShell } from '@/components/layout'
import { PageHeader, Skeleton, SkeletonTable } from '@/components/ui'

/** Mirrors the forecasting page: PageHeader with action, toolbar, then the framed task table. */
export default function Loading() {
  return (
    <DashboardPageShell role="status" aria-label="Loading forecasts" aria-busy="true">
      <PageHeader loading size="sm" actions={<Skeleton className="h-8 w-32 rounded-[7px]" />} />
      <SkeletonTable rows={5} columns={7} />
    </DashboardPageShell>
  )
}
