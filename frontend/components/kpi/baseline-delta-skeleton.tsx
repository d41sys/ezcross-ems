'use client'

import { DashboardPageShell } from '@/components/layout'
import { Card, CardContent, PageHeader, Skeleton, SkeletonChart, SkeletonStat } from '@/components/ui'

export function BaselineDeltaSkeleton() {
  return (
    <DashboardPageShell>
      <PageHeader
        title="Baseline-Delta & Grid Limits"
        description="Compare persisted simulation runs against committed schedules and test time-varying grid connection limits."
        loading
      />
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <Card><CardContent className="p-4"><SkeletonStat /></CardContent></Card>
        <Card><CardContent className="p-4"><SkeletonStat /></CardContent></Card>
        <Card><CardContent className="p-4"><SkeletonStat /></CardContent></Card>
        <Card><CardContent className="p-4"><SkeletonStat /></CardContent></Card>
      </div>
      <Card>
        <CardContent className="space-y-4 p-6">
          <Skeleton variant="text" className="h-5 w-48" />
          <SkeletonChart />
        </CardContent>
      </Card>
    </DashboardPageShell>
  )
}
