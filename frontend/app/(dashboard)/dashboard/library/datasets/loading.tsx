import { PageHeader, Skeleton, SkeletonTable } from '@/components/ui'

const STATS = ['Total datasets', 'Total volume', 'Time-series rows', 'Categories'].map((label) => ({ label, value: '' }))

export default function DatasetsLoading() {
  return (
    <div
      role="status"
      aria-label="Loading datasets"
      aria-busy="true"
      className="look-grid min-h-full bg-(--surface-canvas) p-2.5"
    >
      <div className="flex w-full flex-col gap-3">
        <div className="rounded-xl border border-(--border-default) bg-(--surface-bg) px-4 py-3.5">
          <PageHeader title="Datasets" size="sm" loading actions={<Skeleton className="h-8 w-32 rounded-[7px]" />} stats={STATS} />
        </div>
        <div className="rounded-xl border border-(--border-default) bg-(--surface-bg) p-3.5">
          <SkeletonTable rows={5} columns={5} />
        </div>
      </div>
    </div>
  )
}
