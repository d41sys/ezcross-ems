'use client'

import {
  Alert,
  AlertDescription,
  AlertTitle,
  Button,
  Card,
  CardContent,
  Skeleton,
  SkeletonChart,
  SkeletonStat,
} from '@/components/ui'

export function RollingHorizonLoading({
  label = 'Loading rolling-horizon dispatch workbench',
}: {
  label?: string
}) {
  return (
    <div
      role="status"
      aria-label={label}
      className="mx-auto flex w-full max-w-7xl flex-col gap-6 p-6"
    >
      <div className="flex flex-col gap-2">
        <Skeleton className="h-7 w-72" />
        <Skeleton className="h-4 w-96" />
      </div>

      <Card>
        <CardContent className="grid gap-4 pt-6 sm:grid-cols-2 lg:grid-cols-4">
          <SkeletonStat />
          <SkeletonStat />
          <SkeletonStat />
          <SkeletonStat />
        </CardContent>
      </Card>

      <div className="grid gap-6 lg:grid-cols-3">
        <Card className="lg:col-span-2">
          <CardContent className="pt-6">
            <SkeletonChart className="h-80" />
          </CardContent>
        </Card>
        <Card>
          <CardContent className="flex flex-col gap-3 pt-6">
            <Skeleton className="h-5 w-40" />
            <Skeleton className="h-16 w-full" />
            <Skeleton className="h-16 w-full" />
            <Skeleton className="h-16 w-full" />
          </CardContent>
        </Card>
      </div>
    </div>
  )
}

export function RollingHorizonError({
  error,
  reset,
}: {
  error: Error & { digest?: string }
  reset: () => void
}) {
  return (
    <div className="flex min-h-[60vh] items-center justify-center p-6">
      <div className="max-w-md text-center">
        <Alert variant="danger" aria-live="assertive" className="p-6">
          <AlertTitle className="mb-2 text-lg font-semibold text-(--text-default)">
            Rolling-horizon dispatch workbench failed to load
          </AlertTitle>
          <AlertDescription className="mb-4">
            {error?.message || 'An unexpected error occurred while loading dispatch studies.'}
          </AlertDescription>
          <Button type="button" variant="outline" onClick={reset}>
            Try again
          </Button>
        </Alert>
      </div>
    </div>
  )
}
