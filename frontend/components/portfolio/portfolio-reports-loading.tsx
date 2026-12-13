import { DashboardPageShell } from '@/components/layout'
import {
  PageHeader,
  Skeleton,
  SkeletonChart,
  SkeletonTable,
  Text,
} from '@/components/ui'

const STAT_PLACEHOLDERS = Array.from({ length: 5 }, (_, i) => ({
  label: `stat-${i}`,
  value: null,
}))

export function PortfolioReportsLoading() {
  return (
    <DashboardPageShell
      role="status"
      aria-label="Loading portfolio benchmark and study reports"
      aria-busy="true"
    >
      <Text className="sr-only">Loading portfolio benchmark and study reports</Text>
      <PageHeader
        loading
        actions={
          <>
            <Skeleton variant="pill" className="h-8 w-44" />
            <Skeleton variant="pill" className="h-8 w-24" />
          </>
        }
        stats={STAT_PLACEHOLDERS}
      />
      <div className="rounded-xl border border-(--border-default) bg-(--surface-bg) p-4">
        <SkeletonChart />
      </div>
      <div className="rounded-xl border border-(--border-default) bg-(--surface-bg) p-4">
        <SkeletonTable rows={5} columns={8} />
      </div>
    </DashboardPageShell>
  )
}
