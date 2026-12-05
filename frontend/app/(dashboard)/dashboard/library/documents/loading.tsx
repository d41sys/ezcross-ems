import { PageHeader, Skeleton } from '@/components/ui'

export default function Loading() {
  return (
    <div
      role="status"
      aria-label="Loading documents"
      aria-busy="true"
      className="look-grid min-h-full bg-(--surface-canvas) p-2.5"
    >
      <div className="flex w-full flex-col gap-4 rounded-xl border border-(--border-default) bg-(--surface-bg) px-5 py-4">
        <PageHeader loading size="sm" />
        <Skeleton className="h-9 w-80 rounded-[8px]" />
        <Skeleton className="h-64 w-full rounded-xl" />
      </div>
    </div>
  )
}
