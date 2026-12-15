import { DashboardPageShell } from '@/components/layout/dashboard-page-shell'
import {
  PageHeader,
  Skeleton,
  SkeletonCard,
  SkeletonChart,
  SkeletonTable,
  Text,
} from '@/components/ui'

const STAT_PLACEHOLDERS = Array.from({ length: 4 }, (_, i) => ({
  label: `stat-${i}`,
  value: null,
}))

export function MarketComplianceLoading({
  label = 'Loading market compliance workbench',
}: {
  label?: string
}) {
  return (
    <DashboardPageShell role="status" aria-label={label} aria-busy="true">
      <Text className="sr-only">{label}</Text>
      <PageHeader
        loading
        actions={
          <>
            <Skeleton variant="pill" className="h-8 w-36" />
            <Skeleton variant="pill" className="h-8 w-32" />
          </>
        }
        stats={STAT_PLACEHOLDERS}
      />
      <div className="grid gap-4 lg:grid-cols-3">
        <SkeletonCard media={false} className="h-40 justify-between lg:col-span-2" />
        <SkeletonCard media={false} className="h-40 justify-between" />
      </div>
      <SkeletonChart />
      <SkeletonTable rows={5} columns={6} />
    </DashboardPageShell>
  )
}
