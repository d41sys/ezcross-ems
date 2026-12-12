import { PageHeader, Skeleton, SkeletonChart, SkeletonTable } from '@/components/ui'

const STATS = ['Mean price', 'Min / Max', 'Peak spread', 'Negative intervals'].map((label) => ({
  label,
  value: '',
}))

export function DayAheadPriceLoading() {
  return (
    <div
      role="status"
      aria-label="Loading day-ahead market prices"
      aria-busy="true"
      className="look-grid min-h-full bg-(--surface-canvas) p-2.5"
    >
      <div className="flex w-full flex-col gap-3">
        <div className="rounded-(--radius-xl) border border-(--border-default) bg-(--surface-bg) px-4 py-3.5">
          <PageHeader
            title="Day-Ahead Market Prices"
            size="sm"
            loading
            actions={<Skeleton className="h-8 w-40 rounded-[7px]" />}
            stats={STATS}
          />
        </div>
        <div className="rounded-(--radius-xl) border border-(--border-default) bg-(--surface-bg) p-4">
          <SkeletonChart className="h-80" />
        </div>
        <div className="rounded-(--radius-xl) border border-(--border-default) bg-(--surface-bg) p-3.5">
          <SkeletonTable rows={6} columns={4} />
        </div>
      </div>
    </div>
  )
}
