import { DashboardPageShell } from '@/components/layout'
import { PageHeader, SkeletonTable } from '@/components/ui'

export default function DocumentsLoading() {
  return (
    <DashboardPageShell>
      <div className="flex flex-col gap-6">
        <PageHeader title="Documents" loading />
        <SkeletonTable rows={4} columns={3} />
      </div>
    </DashboardPageShell>
  )
}
