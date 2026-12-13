import { DashboardPageShell } from '@/components/layout'
import { Card, CardContent, Skeleton, SkeletonChart, SkeletonStat } from '@/components/ui'

export function HeavyIndustryOffshoreLoading() {
  return (
    <DashboardPageShell>
      <div className="flex flex-col gap-6">
        <div className="flex flex-col gap-2">
          <Skeleton className="h-7 w-72" />
          <Skeleton className="h-4 w-96" />
        </div>
        <Skeleton className="h-10 w-full max-w-xl" />
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          {[0, 1, 2, 3].map((idx) => (
            <Card key={idx}>
              <CardContent className="p-4">
                <SkeletonStat />
              </CardContent>
            </Card>
          ))}
        </div>
        <div className="grid gap-4 lg:grid-cols-2">
          <Card>
            <CardContent className="p-4">
              <SkeletonChart />
            </CardContent>
          </Card>
          <Card>
            <CardContent className="p-4">
              <SkeletonChart />
            </CardContent>
          </Card>
        </div>
      </div>
    </DashboardPageShell>
  )
}
