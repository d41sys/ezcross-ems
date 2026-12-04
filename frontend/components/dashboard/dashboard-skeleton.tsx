import { DashboardPageShell } from '@/components/layout'
import { PageHeader, Skeleton, Text } from '@/components/ui'

/**
 * Home's layout, shared by `DashboardClient` and `DashboardSkeleton` so the loading state occupies the same frame as the
 * loaded page: the AI bar on top, then from 1024px a 264px rail of two tinted blocks beside the result, both columns
 * ending on one line.
 */
export const HOME_LAYOUT = {
  // Delicate dotted neutral canvas holding flat hairline cards; relative so the focused AI composer can blur the workspace behind it.
  page: 'relative look-grid flex min-h-full flex-col lg:h-full lg:min-h-[40rem]',
  top: 'flex shrink-0 justify-center px-3 pt-3 pb-1.5',
  // The rail keeps 264px at every width: at 240px a building name and the finish date did not fit.
  frame: 'grid min-h-0 flex-1 lg:grid-cols-[264px_minmax(0,1fr)] lg:grid-rows-[minmax(0,1fr)]',
  // The left column holds two hairline cards parted by 8px of canvas.
  rail: 'm-2.5 flex min-h-0 min-w-0 flex-col gap-2.5',
  // The result sits on a flat hairline card with zero drop shadow.
  main: 'm-2.5 flex min-h-0 min-w-0 flex-col rounded-xl border border-(--border-default) bg-(--surface-bg) shadow-none lg:ml-0',
} as const

/** Subtitle of the activity page (shared with its loading state). */
export const ACTIVITY_DESCRIPTION = 'Every change to your environments, runs, schedules and datasets, newest first.'

/** Icon-timeline silhouettes: disc, title line, description line. */
export function ActivityRowsSkeleton({ rows }: { rows: number }) {
  return (
    <div className="flex flex-col gap-4" aria-hidden="true">
      {Array.from({ length: rows }, (_, r) => (
        <div key={r} className="flex gap-3">
          <Skeleton variant="circular" className="size-7 shrink-0" />
          <div className="flex min-w-0 flex-1 flex-col gap-1.5 pt-1">
            <Skeleton variant="text" className="h-3.5 w-3/5" />
            <Skeleton variant="text" className="h-3 w-4/5" />
          </div>
        </div>
      ))}
    </div>
  )
}

/** Loading state of Home: the AI bar, the rail's two blocks and the result, as silhouettes. */
export function DashboardSkeleton({ label = 'Loading home' }: { label?: string }) {
  return (
    <div role="status" aria-label={label} aria-busy="true" className={HOME_LAYOUT.page}>
      <Text className="sr-only">{label}</Text>
      <div className={HOME_LAYOUT.top} aria-hidden="true">
        <Skeleton className="h-[82px] w-full max-w-2xl rounded-xl" />
      </div>
      <div className={HOME_LAYOUT.frame} aria-hidden="true">
        <div className={HOME_LAYOUT.rail}>
          <Skeleton className="h-28 rounded-xl" />
          <Skeleton className="min-h-48 flex-1 rounded-xl" />
        </div>
        <div className={`${HOME_LAYOUT.main} gap-4 p-4`}>
          <Skeleton className="h-12 w-80 max-w-full rounded-md" />
          <Skeleton className="min-h-72 flex-1 rounded-md" />
          <Skeleton className="h-24 rounded-md" />
        </div>
      </div>
    </div>
  )
}

/** Loading state of the activity page: real header, toolbar and day-grouped timeline silhouettes. */
export function ActivitySkeleton({ label = 'Loading activity' }: { label?: string }) {
  return (
    <DashboardPageShell
      role="status"
      aria-label={label}
      aria-busy="true"
      header={
        <PageHeader
          back={{ href: '/dashboard', label: 'Dashboard' }}
          title="Activity"
          description={ACTIVITY_DESCRIPTION}
        />
      }
    >
      <Text className="sr-only">{label}</Text>
      <div className="flex min-h-9 items-center gap-2" aria-hidden="true">
        <Skeleton className="h-9 w-full max-w-xs" />
        <Skeleton className="h-9 w-20" />
        <Skeleton className="h-9 w-32" />
      </div>
      <div className="flex flex-col gap-2">
        <div className="border-b border-(--border-subtle) pb-2" aria-hidden="true">
          <Skeleton variant="text" className="h-3 w-24" />
        </div>
        <ActivityRowsSkeleton rows={8} />
      </div>
    </DashboardPageShell>
  )
}
