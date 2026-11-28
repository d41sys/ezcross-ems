import { PlayCircle } from 'lucide-react'
import { DashboardPageShell } from '@/components/layout'
import { PageHeader, Skeleton, SkeletonTable } from '@/components/ui'

export default function Loading() {
  return (
    <DashboardPageShell role="status" aria-label="Loading simulations">
      <PageHeader loading titleAs="h2" size="sm" icon={<PlayCircle aria-hidden="true" />} eyebrow="Energy optimisation" />
      <Skeleton className="h-9 w-full max-w-sm" />
      <SkeletonTable rows={5} columns={5} />
    </DashboardPageShell>
  )
}
