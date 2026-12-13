'use client'

import { DashboardPageShell } from '@/components/layout'
import { Card, CardContent, CardHeader, Skeleton, SkeletonChart, SkeletonStat } from '@/components/ui'

export function RenewableThermalHubsLoading() {
  return (
    <DashboardPageShell spacing="default">
      <div className="flex flex-col gap-3">
        <Skeleton variant="text" className="h-4 w-44" />
        <Skeleton variant="text" className="h-7 w-96" />
        <Skeleton variant="text" className="h-4 w-full max-w-2xl" />
      </div>

      <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
        <SkeletonStat />
        <SkeletonStat />
        <SkeletonStat />
        <SkeletonStat />
      </div>

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader>
            <Skeleton variant="text" className="h-5 w-48" />
          </CardHeader>
          <CardContent>
            <SkeletonChart />
          </CardContent>
        </Card>
        <Card>
          <CardHeader>
            <Skeleton variant="text" className="h-5 w-48" />
          </CardHeader>
          <CardContent>
            <SkeletonChart />
          </CardContent>
        </Card>
      </div>
    </DashboardPageShell>
  )
}
