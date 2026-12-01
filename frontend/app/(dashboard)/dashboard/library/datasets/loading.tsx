import { DashboardPageShell } from '@/components/layout'
import { PageHeader, SkeletonTable } from '@/components/ui'

export default function DatasetsLoading() {
  return (
    <DashboardPageShell>
      <div className="flex flex-col gap-6">
        <PageHeader title="Datasets" loading />
        <SkeletonTable rows={4} columns={5} />
      </div>
    </DashboardPageShell>
  )
}
