import { PageHeader, Skeleton } from '@/components/ui'

const STATS = ['Active engines', 'Available algorithms', 'Service'].map((label) => ({ label, value: '' }))

export default function OptimizationAlgorithmsLoading() {
  return (
    <div
      role="status"
      aria-label="Loading optimization algorithms"
      aria-busy="true"
      className="look-grid min-h-full bg-(--surface-canvas) p-2.5"
    >
      <div className="flex w-full flex-col gap-3">
        <div className="rounded-xl border border-(--border-default) bg-(--surface-bg) px-4 py-3.5">
          <PageHeader title="Optimization algorithms" size="sm" loading actions={<Skeleton className="h-8 w-36 rounded-[7px]" />} stats={STATS} />
        </div>
        <div className="grid gap-2.5 rounded-xl border border-(--border-default) bg-(--surface-bg) p-3.5 md:grid-cols-2">
          <Skeleton className="h-20 w-full rounded-[9px]" />
          <Skeleton className="h-20 w-full rounded-[9px]" />
          <Skeleton className="h-20 w-full rounded-[9px]" />
          <Skeleton className="h-20 w-full rounded-[9px]" />
        </div>
      </div>
    </div>
  )
}
