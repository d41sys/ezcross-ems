import { DashboardPageShell } from '@/components/layout'
import {
  PageHeader,
  Skeleton,
  SkeletonCard,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
  Text,
} from '@/components/ui'
import { cn } from '@/lib/utils'

/**
 * Dashboard grid, shared by `DashboardClient` and `DashboardSkeleton` so the loading
 * state occupies the same columns and section rhythm as the loaded page.
 */
export const DASHBOARD_LAYOUT = {
  main: 'grid min-w-0 items-start gap-4 lg:grid-cols-[minmax(0,1fr)_340px]',
  column: 'flex min-w-0 flex-col gap-4',
  section: 'flex min-w-0 flex-col gap-3',
  sectionHeading: 'flex h-9 items-center justify-between gap-3',
  cards: 'grid gap-4 sm:grid-cols-2 xl:grid-cols-3',
  card: 'h-40',
} as const

/** Rows the dashboard's runs and schedules tables show. */
export const DASHBOARD_LIST_ROWS = 5
/** Subtitle of the activity page (shared with its loading state). */
export const ACTIVITY_DESCRIPTION = 'Every change to your environments, runs, schedules and datasets, newest first.'
/** Entries the dashboard's recent-activity table shows. */
export const DASHBOARD_ACTIVITY_ROWS = 5

function HeadingSkeleton({ action = true }: { action?: boolean }) {
  return (
    <div className={DASHBOARD_LAYOUT.sectionHeading} aria-hidden="true">
      <Skeleton variant="text" className="h-4 w-32" />
      {action ? <Skeleton variant="pill" className="h-8 w-20" /> : null}
    </div>
  )
}

/** A framed `Table` whose cells hold skeleton bars; `twoLine` rows mirror name + caption cells. */
function TableSkeleton({ columns, rows, twoLine = false }: { columns: number; rows: number; twoLine?: boolean }) {
  const end = (c: number) => (c === columns - 1 && columns > 1 ? 'ml-auto' : undefined)
  return (
    <Table framed aria-hidden="true">
      <TableHeader>
        <TableRow>
          {Array.from({ length: columns }, (_, c) => (
            <TableHead key={c}>
              <Skeleton variant="text" className={cn('block h-3', c === 0 ? 'w-24' : 'w-14', end(c))} />
            </TableHead>
          ))}
        </TableRow>
      </TableHeader>
      <TableBody>
        {Array.from({ length: rows }, (_, r) => (
          <TableRow key={r}>
            {Array.from({ length: columns }, (_, c) => (
              <TableCell key={c}>
                {c === columns - 1 && columns > 2 ? (
                  <Skeleton variant="pill" className={cn('block h-4.5 w-20', end(c))} />
                ) : (
                  <div className="flex flex-col gap-1">
                    <Skeleton variant="text" className={cn('block h-4', c === 0 ? 'w-40' : 'w-16', end(c))} />
                    {twoLine && c === 0 ? <Skeleton variant="text" className="block h-3 w-24" /> : null}
                  </div>
                )}
              </TableCell>
            ))}
          </TableRow>
        ))}
      </TableBody>
    </Table>
  )
}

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

/** Four placeholder metrics: `PageHeader loading` renders each as a skeleton metric card. */
const STAT_PLACEHOLDERS = Array.from({ length: 4 }, (_, i) => ({ label: `stat-${i}`, value: null }))

/** Loading state of the dashboard: the loaded page's grid filled with Skeleton presets. */
export function DashboardSkeleton({ label = 'Loading dashboard' }: { label?: string }) {
  return (
    <DashboardPageShell
      role="status"
      aria-label={label}
      aria-busy="true"
      header={
        <PageHeader
          loading
          actions={
            <>
              <Skeleton variant="pill" className="h-8 w-32" />
              <Skeleton variant="pill" className="h-8 w-36" />
            </>
          }
          stats={STAT_PLACEHOLDERS}
        />
      }
    >
      <Text className="sr-only">{label}</Text>
      <div className={DASHBOARD_LAYOUT.main}>
        <div className={DASHBOARD_LAYOUT.column}>
          <div className={DASHBOARD_LAYOUT.section}>
            <HeadingSkeleton action={false} />
            <div className="flex min-h-9 items-center justify-between gap-2" aria-hidden="true">
              <Skeleton className="h-9 w-full max-w-xs" />
              <Skeleton className="h-9 w-52" />
            </div>
            <div className={DASHBOARD_LAYOUT.cards}>
              {Array.from({ length: 3 }, (_, i) => (
                <SkeletonCard key={i} media={false} className={cn(DASHBOARD_LAYOUT.card, 'justify-between')} />
              ))}
            </div>
          </div>
          <div className={DASHBOARD_LAYOUT.section}>
            <HeadingSkeleton />
            <TableSkeleton rows={DASHBOARD_LIST_ROWS} columns={4} />
          </div>
        </div>
        <div className={DASHBOARD_LAYOUT.column}>
          <div className={DASHBOARD_LAYOUT.section}>
            <HeadingSkeleton />
            <TableSkeleton rows={DASHBOARD_LIST_ROWS} columns={2} />
          </div>
          <div className={DASHBOARD_LAYOUT.section}>
            <HeadingSkeleton />
            <TableSkeleton rows={DASHBOARD_ACTIVITY_ROWS} columns={2} twoLine />
          </div>
        </div>
      </div>
    </DashboardPageShell>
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
