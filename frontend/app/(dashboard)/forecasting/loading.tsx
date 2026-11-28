import { DashboardPageShell } from '@/components/layout'
import { PageHeader, Skeleton, SkeletonTable } from '@/components/ui'

const STATS = ['a', 'b', 'c', 'd'].map((label) => ({ label, value: '' }))

/** Mirrors the forecasting list: header with the create action and its stats card, then the paginated task table. */
export default function Loading() {
  return (
    <DashboardPageShell role="status" aria-label="Loading forecasts" aria-busy="true">
      <PageHeader loading actions={<Skeleton variant="pill" className="h-9 w-36" />} stats={STATS} />
      <SkeletonTable rows={5} columns={7} />
    </DashboardPageShell>
  )
}
