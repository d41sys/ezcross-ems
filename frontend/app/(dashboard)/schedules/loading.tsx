import { DashboardPageShell } from '@/components/layout'
import { PageHeader, Skeleton } from '@/components/ui'

export default function SchedulesLoading() {
  return (
    <DashboardPageShell
      header={
        <PageHeader
          title="Schedules"
          description="Recurring experiment runs dispatched automatically by the Celery beat worker."
          actions={<Skeleton className="h-8 w-32 shrink-0" />}
        />
      }
    >
      <div className="flex flex-col gap-4">
        <div className="flex flex-wrap items-center gap-2">
          <Skeleton className="h-9 w-56" />
          <Skeleton className="h-9 w-40" />
          <Skeleton className="h-9 w-40" />
        </div>
        <div className="flex flex-col gap-3">
          {Array.from({ length: 3 }).map((_, i) => (
            <Skeleton key={i} className="h-28 w-full rounded-lg" />
          ))}
        </div>
      </div>
    </DashboardPageShell>
  )
}
