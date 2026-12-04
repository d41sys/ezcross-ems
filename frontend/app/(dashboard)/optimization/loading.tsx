import { PageHeader, Skeleton, SkeletonTable } from '@/components/ui'

const STATS = ['Total runs', 'Completed', 'In progress', 'Failed'].map((label) => ({ label, value: '' }))

/** Mirrors the optimization workbench: hairline header card + stats, then the framed runs table. */
export default function Loading() {
  return (
    <div
      role="status"
      aria-label="Loading optimization runs"
      aria-busy="true"
      className="look-grid min-h-full bg-(--surface-canvas) p-2.5"
    >
      <div className="mx-auto flex w-full max-w-[1440px] flex-col gap-3">
        <div className="rounded-xl border border-(--border-default) bg-(--surface-bg) px-4 py-3.5">
          <PageHeader loading size="sm" actions={<Skeleton className="h-8 w-28 rounded-[7px]" />} stats={STATS} />
        </div>
        <div className="rounded-xl border border-(--border-default) bg-(--surface-bg) p-3.5">
          <SkeletonTable rows={5} columns={6} />
        </div>
      </div>
    </div>
  )
}
