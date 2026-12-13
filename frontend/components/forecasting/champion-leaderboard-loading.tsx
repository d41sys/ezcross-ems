import { Card, CardContent, CardHeader, Skeleton, SkeletonTable, Stack } from '@/components/ui'

export function ChampionLeaderboardLoading() {
  return (
    <Stack gap={6} aria-busy="true" role="status">
      <div className="space-y-2">
        <Skeleton variant="text" className="h-7 w-72" />
        <Skeleton variant="text" className="h-4 w-96 max-w-full" />
      </div>

      <Card>
        <CardHeader>
          <Skeleton variant="text" className="h-5 w-48" />
          <Skeleton variant="text" className="h-4 w-64" />
        </CardHeader>
        <CardContent>
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
            <Skeleton className="h-16 w-full rounded-lg" />
            <Skeleton className="h-16 w-full rounded-lg" />
            <Skeleton className="h-16 w-full rounded-lg" />
          </div>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <Skeleton variant="text" className="h-5 w-52" />
        </CardHeader>
        <CardContent>
          <SkeletonTable rows={4} columns={6} />
        </CardContent>
      </Card>
    </Stack>
  )
}
