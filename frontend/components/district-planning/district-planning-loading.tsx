'use client'

import { DashboardPageShell } from '@/components/layout'
import {
  Alert,
  AlertDescription,
  AlertTitle,
  Button,
  Skeleton,
  SkeletonCard,
  SkeletonChart,
  SkeletonStat,
} from '@/components/ui'

export function DistrictPlanningLoading() {
  return (
    <DashboardPageShell maxWidth="7xl" spacing="default">
      <div className="flex flex-col gap-2">
        <Skeleton className="h-7 w-72" />
        <Skeleton className="h-4 w-96 max-w-full" />
      </div>
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <SkeletonStat />
        <SkeletonStat />
        <SkeletonStat />
        <SkeletonStat />
      </div>
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <SkeletonChart />
        <SkeletonChart />
      </div>
      <SkeletonCard />
    </DashboardPageShell>
  )
}

interface DistrictPlanningErrorViewProps {
  message?: string
  onRetry: () => void
}

export function DistrictPlanningErrorView({
  message,
  onRetry,
}: DistrictPlanningErrorViewProps) {
  return (
    <div className="flex min-h-[60vh] items-center justify-center p-6">
      <div className="w-full max-w-md text-center">
        <Alert variant="danger" aria-live="assertive" className="p-6">
          <AlertTitle className="mb-2 text-lg font-semibold text-(--text-default)">
            District planning workbench failed to load
          </AlertTitle>
          <AlertDescription className="mb-4">
            {message || 'An unexpected error occurred while rendering the district planning view.'}
          </AlertDescription>
          <Button type="button" variant="outline" onClick={onRetry}>
            Try again
          </Button>
        </Alert>
      </div>
    </div>
  )
}
