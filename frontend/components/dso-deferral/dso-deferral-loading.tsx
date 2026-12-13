import { Card, CardContent, Skeleton, SkeletonChart, SkeletonStat } from '@/components/ui'

export function DsoDeferralLoading() {
  return (
    <div
      role="status"
      aria-label="Loading DSO deferral, dynamic line rating, and harmonics studio"
      className="mx-auto flex w-full max-w-[1400px] flex-col gap-6 p-6"
    >
      <div className="flex flex-col gap-2">
        <Skeleton variant="text" className="h-4 w-40" />
        <Skeleton variant="text" className="h-7 w-96" />
        <Skeleton variant="text" className="h-4 w-[520px] max-w-full" />
      </div>
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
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
        <CardContent className="p-6">
          <SkeletonChart />
        </CardContent>
      </Card>
    </div>
  )
}
