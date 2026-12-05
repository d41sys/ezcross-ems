import { PageHeader, Skeleton, SkeletonTable } from '@/components/ui'

const STATS = ['Total runs', 'Completed', 'In progress', 'Failed'].map((label) => ({ label, value: '' }))

export default function Loading() {
  return (
    <div
      role="status"
      aria-label="Loading experiments"
      aria-busy="true"
      className="look-grid min-h-full bg-(--surface-canvas) p-2.5"
    >
      <div className="flex w-full flex-col gap-3">
        <div className="rounded-xl border border-(--border-default) bg-(--surface-bg) px-4 py-3.5">
          <PageHeader loading titleAs="h2" size="sm" actions={<Skeleton className="h-8 w-32 rounded-[7px]" />} stats={STATS} />
        </div>
        <div className="rounded-xl border border-(--border-default) bg-(--surface-bg) p-3.5">
          <SkeletonTable rows={5} columns={6} />
        </div>
      </div>
    </div>
  )
}
