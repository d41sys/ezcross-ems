import { Card, CardContent, CardHeader, Skeleton, SkeletonChart, SkeletonStat } from '@/components/ui'

export function StochasticStabilityLoading() {
  return (
    <div className="mx-auto flex w-full max-w-7xl flex-col gap-6 p-6">
      <div className="flex flex-col gap-2">
        <Skeleton className="h-4 w-44" />
        <Skeleton className="h-8 w-96" />
        <Skeleton className="h-4 w-full max-w-2xl" />
      </div>

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <SkeletonStat />
        <SkeletonStat />
        <SkeletonStat />
        <SkeletonStat />
      </div>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <Card rounded="xl">
          <CardHeader>
            <Skeleton className="h-5 w-52" />
          </CardHeader>
          <CardContent>
            <SkeletonChart className="h-72" />
          </CardContent>
        </Card>
        <Card rounded="xl">
          <CardHeader>
            <Skeleton className="h-5 w-52" />
          </CardHeader>
          <CardContent>
            <SkeletonChart className="h-72" />
          </CardContent>
        </Card>
      </div>
    </div>
  )
}
