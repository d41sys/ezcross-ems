import { DashboardPageShell } from '@/components/layout'
import { PageHeader, Skeleton, SkeletonTable } from '@/components/ui'

export default function LibraryLoading() {
  return (
    <DashboardPageShell
      header={
        <PageHeader
          eyebrow="Workspace resources"
          title="Library"
          description="Workspace-wide resources: simulations, datasets, and reference documents."
        />
      }
    >
      {/* Tab strip, toolbar and table of the Simulations tab */}
      <div className="flex gap-0 border-b border-(--border-subtle)">
        {[20, 14, 20].map((width, i) => (
          <div key={i} className="-mb-px flex items-center gap-2 border-b-2 border-transparent px-4 py-2.5">
            <Skeleton className="size-3.5" />
            <Skeleton className="h-3.5" width={width * 4} />
          </div>
        ))}
      </div>
      <div className="flex flex-col gap-4">
        <div className="flex items-center gap-2">
          <Skeleton className="h-9 w-full max-w-sm" />
          <Skeleton className="h-9 w-32 shrink-0" />
        </div>
        <SkeletonTable rows={4} columns={5} />
      </div>
    </DashboardPageShell>
  )
}
