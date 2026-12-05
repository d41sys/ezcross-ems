import { PageHeader, Skeleton, SkeletonChart, SkeletonTable } from '@/components/ui'

export default function Loading() {
  return (
    <div
      role="status"
      aria-label="Loading run comparison"
      aria-busy="true"
      className="look-grid min-h-full bg-(--surface-canvas) p-2.5"
    >
      <div className="flex w-full flex-col gap-3">
        <div className="rounded-xl border border-(--border-default) bg-(--surface-bg) px-4 py-3.5">
          <PageHeader loading size="sm" />
        </div>
        <div className="grid gap-3 rounded-xl border border-(--border-default) bg-(--surface-bg) p-3.5 sm:grid-cols-2 lg:grid-cols-3">
          <Skeleton className="h-18 w-full rounded-lg" />
          <Skeleton className="h-18 w-full rounded-lg" />
          <Skeleton className="h-18 w-full rounded-lg" />
        </div>
        <div className="rounded-xl border border-(--border-default) bg-(--surface-bg) p-3.5">
          <SkeletonTable rows={6} columns={4} />
        </div>
        <div className="grid gap-3 lg:grid-cols-3">
          <SkeletonChart />
          <SkeletonChart />
          <SkeletonChart />
        </div>
      </div>
    </div>
  )
}
