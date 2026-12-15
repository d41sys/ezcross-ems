'use client'

import { DashboardPageShell } from '@/components/layout'
import { PageHeader, Skeleton } from '@/components/ui'

export function AlertsSkeleton() {
  return (
    <DashboardPageShell
      header={
        <PageHeader
          title="Alerts & Data Quality"
          description="Configure threshold alert rules and monitor continuous dataset quality scores."
          actions={<Skeleton className="h-8 w-32 shrink-0" />}
        />
      }
    >
      <div className="flex flex-col gap-5">
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          {[0, 1, 2, 3].map((i) => (
            <Skeleton key={i} className="h-24 w-full rounded-lg" />
          ))}
        </div>
        <Skeleton className="h-9 w-64 rounded-md" />
        <div className="flex flex-col gap-2">
          {[0, 1, 2].map((i) => (
            <Skeleton key={i} className="h-14 w-full rounded-lg" />
          ))}
        </div>
      </div>
    </DashboardPageShell>
  )
}
