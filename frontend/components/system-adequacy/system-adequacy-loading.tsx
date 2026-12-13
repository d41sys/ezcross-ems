import { Skeleton, SkeletonCard, SkeletonChart, SkeletonStat } from '@/components/ui'

export function SystemAdequacyLoading() {
  return (
    <div className="mx-auto flex w-full max-w-7xl flex-col gap-6 p-6">
      <div className="flex flex-col gap-2">
        <Skeleton className="h-7 w-72" />
        <Skeleton className="h-4 w-[28rem] max-w-full" />
      </div>
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <SkeletonStat />
        <SkeletonStat />
        <SkeletonStat />
        <SkeletonStat />
      </div>
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
        <div className="lg:col-span-4">
          <SkeletonCard />
        </div>
        <div className="lg:col-span-8">
          <SkeletonChart />
        </div>
      </div>
    </div>
  )
}
