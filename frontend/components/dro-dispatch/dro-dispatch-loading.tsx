'use client'

import {
  Alert,
  AlertDescription,
  AlertTitle,
  Button,
  Card,
  CardContent,
  CardHeader,
  Skeleton,
  SkeletonChart,
  SkeletonStat,
} from '@/components/ui'

export function DroDispatchLoading({ label = 'Loading Wasserstein DRO dispatch workbench' }: { label?: string }) {
  return (
    <div className="flex flex-col gap-5 p-6" role="status" aria-label={label}>
      <div className="flex flex-col gap-2">
        <Skeleton className="h-4 w-36" />
        <Skeleton className="h-8 w-80" />
        <Skeleton className="h-4 w-full max-w-2xl" />
      </div>

      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <SkeletonStat />
        <SkeletonStat />
        <SkeletonStat />
        <SkeletonStat />
      </div>

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
        <Card className="lg:col-span-4">
          <CardHeader>
            <Skeleton className="h-5 w-44" />
          </CardHeader>
          <CardContent className="space-y-3">
            <Skeleton className="h-9 w-full" />
            <Skeleton className="h-9 w-full" />
            <Skeleton className="h-9 w-full" />
            <Skeleton className="h-9 w-full" />
          </CardContent>
        </Card>
        <Card className="lg:col-span-8">
          <CardHeader>
            <Skeleton className="h-5 w-60" />
          </CardHeader>
          <CardContent>
            <SkeletonChart className="h-80 w-full" />
          </CardContent>
        </Card>
      </div>
    </div>
  )
}

export function DroDispatchErrorFallback({
  error,
  reset,
}: {
  error: Error & { digest?: string }
  reset: () => void
}) {
  return (
    <div className="flex min-h-[60vh] items-center justify-center p-6">
      <div className="w-full max-w-md">
        <Alert variant="danger" aria-live="assertive" className="flex-col items-start gap-3 p-6">
          <AlertTitle className="text-base font-semibold">
            Wasserstein DRO workbench failed to load
          </AlertTitle>
          <AlertDescription>
            {error?.message || 'An unexpected error occurred while rendering the dispatch workbench.'}
          </AlertDescription>
          <Button type="button" variant="outline" size="sm" onClick={reset}>
            Try again
          </Button>
        </Alert>
      </div>
    </div>
  )
}
