import { DashboardPageShell } from '@/components/layout'
import { PageHeader, Skeleton, SkeletonTable } from '@/components/ui'

const STATS = ['Total runs', 'Completed', 'In progress', 'Failed'].map((label) => ({ label, value: '' }))

/** Mirrors the optimization page: PageHeader with 4 KPI stat cards, then the framed runs card. */
export default function Loading() {
  return (
    <DashboardPageShell role="status" aria-label="Loading optimization runs" aria-busy="true">
      <PageHeader loading size="sm" actions={<Skeleton className="h-8 w-28 rounded-[7px]" />} stats={STATS} />
      <div className="rounded-xl border border-(--border-default) bg-(--surface-bg) p-3.5">
        <SkeletonTable rows={5} columns={6} />
      </div>
    </DashboardPageShell>
  )
}
