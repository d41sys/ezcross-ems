import {
  PageHeader,
  Skeleton,
  SkeletonCard,
  SkeletonChart,
  SkeletonTable,
  Spinner,
  Text,
} from '@/components/ui'
import { cn } from '@/lib/utils'
import { DashboardPageShell } from './dashboard-page-shell'

interface DashboardLoadingShellProps {
  label?: string
}

/** Four placeholder metrics: `PageHeader loading` renders each as a skeleton cell of the one stats card. */
const STAT_PLACEHOLDERS = Array.from({ length: 4 }, (_, i) => ({ label: `stat-${i}`, value: null }))

/** Loading state of a dashboard-style page: `/dashboard`'s page padding inside the shell's canvas, no panel of its own. */
export function DashboardLoadingShell({ label = 'Loading dashboard' }: DashboardLoadingShellProps) {
  return (
    <DashboardPageShell role="status" aria-label={label} aria-busy="true">
      <Text className="sr-only">{label}</Text>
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
      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
        {Array.from({ length: 3 }, (_, i) => (
          <SkeletonCard key={i} media={false} className="h-40 justify-between" />
        ))}
      </div>
      <div className="rounded-xl border border-(--border-default) bg-(--surface-bg) p-4 shadow-none">
        <SkeletonTable rows={5} columns={4} />
      </div>
    </DashboardPageShell>
  )
}

export interface RouteLoadingShellProps {
  label?: string
  minHeight?: string
  variant?: 'skeleton' | 'spinner'
}

/** Route-level loading state using Skeleton presets + PageHeader loading, with optional spinner mode. */
export function RouteLoadingShell({
  label = 'Loading',
  minHeight = 'min-h-screen',
  variant = 'skeleton',
}: RouteLoadingShellProps) {
  if (variant === 'spinner') {
    return (
      <main
        role="status"
        aria-label={label}
        aria-busy="true"
        className={cn('flex items-center justify-center bg-(--surface-bg)', minHeight)}
      >
        <Spinner size="md" aria-hidden="true" className="size-6 text-(--text-soft)" />
        <Text className="sr-only">{label}</Text>
      </main>
    )
  }

  return (
    <main
      role="status"
      aria-label={label}
      aria-busy="true"
      className={cn('flex flex-col gap-6 p-6 bg-(--surface-bg)', minHeight)}
    >
      <Text className="sr-only">{label}</Text>
      <PageHeader
        loading
        className="min-h-16"
        actions={<Skeleton variant="pill" className="h-9 w-28" />}
      >
        <Skeleton variant="pill" className="h-5 w-32" />
      </PageHeader>
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
        <SkeletonCard className="h-44 justify-between" />
        <SkeletonCard className="h-44 justify-between" />
        <SkeletonCard className="h-44 justify-between" />
      </div>
    </main>
  )
}

export interface ResultsLoadingShellProps {
  label?: string
  /** Same back link the loaded page renders, so the header does not jump. */
  back: { href: string; label: string }
  /** KPI cards in the loaded page's first row. */
  kpis?: number
}

/**
 * Loading state of a run's results page (forecast or optimisation): the real page shell and
 * padding, a compact back header, the result tabs, the KPI row, the main chart and a data table.
 */
export function ResultsLoadingShell({ label = 'Loading results', back, kpis = 5 }: ResultsLoadingShellProps) {
  return (
    <div
      role="status"
      aria-label={label}
      aria-busy="true"
      className="look-grid min-h-full bg-(--surface-canvas) p-2.5"
    >
      <div className="flex w-full flex-col gap-3">
        <Text className="sr-only">{label}</Text>
        <section className="rounded-xl border border-(--border-default) bg-(--surface-bg) px-4 py-3.5 shadow-none">
          <PageHeader
            size="sm"
            loading
            back={back}
            actions={<Skeleton variant="pill" className="h-8 w-32" />}
            stats={Array.from({ length: kpis }, (_, i) => ({ label: `stat-${i}`, value: null }))}
          />
          <div className="mt-3 border-t border-(--border-subtle) pt-2.5">
            <Skeleton className="h-8 w-56 rounded-md" />
          </div>
        </section>
        <div className="rounded-xl border border-(--border-default) bg-(--surface-bg) p-4 shadow-none">
          <SkeletonChart />
        </div>
        <div className="rounded-xl border border-(--border-default) bg-(--surface-bg) p-4 shadow-none">
          <SkeletonTable rows={6} columns={6} />
        </div>
      </div>
    </div>
  )
}

export interface FormLoadingShellProps {
  label?: string
  back: { href: string; label: string }
}

/** Loading state of a create/edit workbench: page shell, back header, a sticky summary rail and form sections. */
export function FormLoadingShell({ label = 'Loading', back }: FormLoadingShellProps) {
  return (
    <DashboardPageShell role="status" aria-label={label} aria-busy="true">
      <Text className="sr-only">{label}</Text>
      <PageHeader loading back={back} />
      <div className="grid grid-cols-1 items-start gap-8 lg:grid-cols-12">
        <SkeletonCard media={false} className="h-96 justify-between lg:col-span-4" />
        <div className="flex flex-col gap-8 lg:col-span-8">
          {Array.from({ length: 3 }, (_, i) => (
            <SkeletonCard key={i} media={false} className="h-56 justify-between" />
          ))}
        </div>
      </div>
    </DashboardPageShell>
  )
}
