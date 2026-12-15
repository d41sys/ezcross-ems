import { DashboardPageShell } from '@/components/layout'
import { Card, CardContent, Skeleton, SkeletonChart, SkeletonStat } from '@/components/ui'

export function CiFlexibilityLoading() {
  return (
    <DashboardPageShell maxWidth="7xl">
      <div className="flex flex-col gap-2">
        <Skeleton className="h-4 w-36" />
        <Skeleton className="h-7 w-80" />
        <Skeleton className="h-4 w-[34rem] max-w-full" />
      </div>

      <div className="flex flex-wrap gap-2">
        <Skeleton className="h-9 w-40" />
        <Skeleton className="h-9 w-40" />
        <Skeleton className="h-9 w-44" />
        <Skeleton className="h-9 w-40" />
      </div>

      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <Card>
          <CardContent className="p-4">
            <SkeletonStat />
          </CardContent>
        </Card>
        <Card>
          <CardContent className="p-4">
            <SkeletonStat />
          </CardContent>
        </Card>
        <Card>
          <CardContent className="p-4">
            <SkeletonStat />
          </CardContent>
        </Card>
        <Card>
          <CardContent className="p-4">
            <SkeletonStat />
          </CardContent>
        </Card>
      </div>

      <Card>
        <CardContent className="p-5">
          <SkeletonChart className="h-[320px]" />
        </CardContent>
      </Card>
    </DashboardPageShell>
  )
}
