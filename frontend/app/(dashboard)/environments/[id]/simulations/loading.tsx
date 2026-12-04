import { PlayCircle } from '@/components/ui/solar-icons'
import { DashboardPageShell } from '@/components/layout'
import { PageHeader, Skeleton, SkeletonTable } from '@/components/ui'

export default function Loading() {
  return (
    <DashboardPageShell role="status" aria-label="Loading experiments">
      <PageHeader loading titleAs="h2" size="sm" icon={<PlayCircle aria-hidden="true" />} />
      <Skeleton className="h-9 w-full max-w-sm" />
      <SkeletonTable rows={5} columns={5} />
    </DashboardPageShell>
  )
}
