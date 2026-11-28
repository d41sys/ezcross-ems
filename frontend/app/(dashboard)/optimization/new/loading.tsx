import { DashboardPageShell } from '@/components/layout'
import { Card, PageHeader, Skeleton } from '@/components/ui'
import { cn } from '@/lib/utils'
import {
  SETUP_CONFIG_PANEL,
  SETUP_GRID,
  SETUP_MAP_HEIGHT,
  SETUP_STICKY,
  SETUP_TREE_INDENT,
  SETUP_TREE_ROW,
} from '@/components/demonstrations/screens/setup-layout'

/** Tree depth per row: environment, a building with three assets, a building with two. */
const TREE_ROWS = [0, 1, 2, 2, 2, 1, 2, 2] as const
const TREE_LABEL_WIDTHS = ['w-28', 'w-24', 'w-28', 'w-20', 'w-24', 'w-24', 'w-28', 'w-20'] as const

function SkeletonField() {
  return (
    <div className="flex flex-col gap-1.5">
      <Skeleton variant="text" className="my-0.5 h-3 w-24" />
      <Skeleton className="h-9 w-full rounded-md" />
    </div>
  )
}

/** Mirrors SetupPage: environment picker, structure card · configuration panel · run card. */
export default function Loading() {
  return (
    <DashboardPageShell role="status" aria-label="Loading optimization setup" aria-busy="true">
      <PageHeader loading back={{ href: '/optimization', label: 'Optimization' }} />
      <div className="flex items-center gap-4">
        <Skeleton variant="text" className="h-3.5 w-20" />
        <Skeleton className="h-9 w-[280px] rounded-md" />
        <Skeleton variant="text" className="h-3 w-40" />
      </div>

      <div className={SETUP_GRID}>
        {/* Structure card */}
        <Card className={SETUP_STICKY}>
          <div className="flex h-11 items-center justify-between border-b border-(--border-subtle) px-4">
            <Skeleton variant="text" className="h-3 w-20" />
            <Skeleton variant="text" className="h-3 w-12" />
          </div>
          <div className="flex flex-col p-2">
            {TREE_ROWS.map((depth, i) => (
              <div key={i} className={cn(SETUP_TREE_ROW, SETUP_TREE_INDENT[depth])}>
                <Skeleton className="size-4 shrink-0 rounded-xs" />
                <Skeleton variant="text" className={cn('h-3', TREE_LABEL_WIDTHS[i])} />
              </div>
            ))}
          </div>
        </Card>

        {/* Configuration panel: header, summary strip, configuration card */}
        <div className={SETUP_CONFIG_PANEL}>
          <div className="flex items-center gap-4">
            <Skeleton className="size-5 shrink-0 rounded-md" />
            <div className="flex flex-col gap-2">
              <Skeleton variant="text" className="h-3 w-24" />
              <Skeleton variant="text" className="h-5 w-48" />
              <Skeleton variant="text" className="h-3 w-40" />
            </div>
          </div>
          <Card>
            <div className="grid grid-cols-4 divide-x divide-(--border-subtle)">
              {Array.from({ length: 4 }, (_, i) => (
                <div key={i} className="flex flex-col gap-2 px-4 py-3">
                  <Skeleton variant="text" className="h-3 w-16" />
                  <Skeleton variant="text" className="h-3.5 w-20" />
                </div>
              ))}
            </div>
          </Card>
          <Card>
            <div className="flex flex-col gap-4 p-5">
              <div className="flex flex-col gap-1.5">
                <Skeleton variant="text" className="h-3.5 w-36" />
                <Skeleton variant="text" className="h-3 w-72" />
              </div>
              <div className="grid grid-cols-2 gap-4">
                {Array.from({ length: 4 }, (_, i) => (
                  <SkeletonField key={i} />
                ))}
              </div>
            </div>
          </Card>
        </div>

        {/* Run card: map, expected impact, run settings, action */}
        <Card className={SETUP_STICKY}>
          <Skeleton
            animation="pulse"
            className="w-full rounded-none border-b border-(--border-subtle)"
            style={{ height: SETUP_MAP_HEIGHT }}
          />
          <div className="flex flex-col gap-3 p-5">
            <Skeleton variant="text" className="my-1 h-3 w-28" />
            <Skeleton className="h-[74px] w-full rounded-lg" />
          </div>
          <div className="flex flex-col gap-4 border-t border-(--border-subtle) p-5">
            <div className="flex flex-col gap-1.5">
              <Skeleton variant="text" className="my-0.5 h-3 w-16" />
              <Skeleton className="h-9 w-full rounded-lg" />
              <Skeleton variant="text" className="my-0.5 h-3 w-3/4" />
            </div>
            <div className="flex flex-col gap-1.5">
              <Skeleton variant="text" className="my-0.5 h-3 w-20" />
              <Skeleton className="h-9 w-full rounded-lg" />
            </div>
            <div className="flex h-9 items-center justify-between">
              <Skeleton variant="text" className="h-3 w-20" />
              <Skeleton variant="text" className="h-3 w-32" />
            </div>
          </div>
          <div className="border-t border-(--border-subtle) p-5">
            <Skeleton className="h-10 w-full rounded-md" />
          </div>
        </Card>
      </div>
    </DashboardPageShell>
  )
}
