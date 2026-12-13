import { Card, CardContent, Skeleton, SkeletonChart, SkeletonStat } from '@/components/ui'
import { DashboardPageShell } from '@/components/layout'

export function IndustrialMunicipalLoading() {
  return (
    <DashboardPageShell maxWidth="4xl">
      <div className="flex flex-col gap-2">
        <Skeleton variant="text" className="h-4 w-44" />
        <Skeleton variant="text" className="h-7 w-96" />
        <Skeleton variant="text" className="h-4 w-full max-w-2xl" />
      </div>

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <SkeletonStat />
        <SkeletonStat />
        <SkeletonStat />
        <SkeletonStat />
      </div>

      <Card rounded="xl">
        <CardContent className="p-5">
          <SkeletonChart />
        </CardContent>
      </Card>
    </DashboardPageShell>
  )
}
