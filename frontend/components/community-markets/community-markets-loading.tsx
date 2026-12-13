import {
  Card,
  CardContent,
  Skeleton,
  SkeletonChart,
  SkeletonStat,
  SkeletonTable,
} from '@/components/ui'

export function CommunityMarketsLoading() {
  return (
    <div className="mx-auto flex w-full max-w-7xl flex-col gap-6 p-6">
      <div className="flex flex-col gap-2">
        <Skeleton variant="text" className="h-4 w-40" />
        <Skeleton variant="text" className="h-8 w-80" />
        <Skeleton variant="text" className="h-4 w-96" />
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
          <SkeletonChart className="h-[320px]" />
        </CardContent>
      </Card>

      <Card>
        <CardContent className="p-6">
          <SkeletonTable rows={6} />
        </CardContent>
      </Card>
    </div>
  )
}
