import { DashboardPageShell } from '@/components/layout'
import { PageHeader, Skeleton, SkeletonTable } from '@/components/ui'

/** Mirrors the optimization page: PageHeader with action, toolbar, then the framed runs table. */
export default function Loading() {
  return (
    <DashboardPageShell role="status" aria-label="Loading optimization runs" aria-busy="true">
      <PageHeader loading size="sm" actions={<Skeleton className="h-8 w-28 rounded-[7px]" />} />
      <SkeletonTable rows={5} columns={6} />
    </DashboardPageShell>
  )
}
