import { Skeleton, SkeletonCard, SkeletonChart, SkeletonStat } from '@/components/ui'

export function AncillaryMarketsLoading() {
  return (
    <div className="mx-auto flex w-full max-w-[1440px] flex-col gap-6 p-6">
      <div className="flex flex-col gap-2">
        <Skeleton variant="text" className="h-4 w-44" />
        <Skeleton variant="text" className="h-8 w-96" />
        <Skeleton variant="text" className="h-4 w-2/3" />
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
        <div className="flex flex-col gap-6 lg:col-span-8">
          <SkeletonChart />
          <SkeletonChart />
        </div>
      </div>
    </div>
  )
}
