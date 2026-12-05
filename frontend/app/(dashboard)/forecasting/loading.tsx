import { DashboardPageShell } from '@/components/layout'
import { PageHeader, Skeleton, SkeletonTable } from '@/components/ui'

const STATS = ['a', 'b', 'c', 'd'].map((label) => ({ label, value: '' }))

/** Mirrors the forecasting page: PageHeader with 4 KPI stat cards, then the framed configurations card. */
export default function Loading() {
  return (
    <DashboardPageShell role="status" aria-label="Loading forecasts" aria-busy="true">
      <PageHeader loading size="sm" actions={<Skeleton className="h-8 w-32 rounded-[7px]" />} stats={STATS} />
      <div className="rounded-xl border border-(--border-default) bg-(--surface-bg) p-3.5">
        <SkeletonTable rows={5} columns={7} />
      </div>
    </DashboardPageShell>
  )
}
