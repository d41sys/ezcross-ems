import { Skeleton } from '@/components/ui'

export default function Loading() {
  return (
    <div className="flex w-full flex-col px-4 pb-10 pt-6 sm:px-6 lg:px-5" aria-busy="true">
      <Skeleton className="mb-3 h-4 w-36 rounded" />
      <div className="mb-5 space-y-2">
        <Skeleton className="h-8 w-56 rounded" />
        <Skeleton className="h-4 w-80 rounded" />
      </div>
      <div className="space-y-5">
        <div className="h-20 rounded-(--radius-sm) border border-(--border-default) bg-(--surface-default)" />
        <div className="h-64 rounded-(--radius-sm) border border-(--border-default) bg-(--surface-default)" />
        <div className="h-72 rounded-(--radius-sm) border border-(--border-default) bg-(--surface-default)" />
      </div>
    </div>
  )
}
