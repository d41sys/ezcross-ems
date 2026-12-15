import { DashboardPageShell } from '@/components/layout'
import {
  PageHeader,
  Skeleton,
  SkeletonCard,
  SkeletonChart,
  Text,
} from '@/components/ui'

const STAT_PLACEHOLDERS = Array.from({ length: 4 }, (_, index) => ({
  label: `stat-${index}`,
  value: null,
}))

export function AgriBipvDesalinationLoading() {
  return (
    <DashboardPageShell
      role="status"
      aria-label="Loading Agrivoltaics, BIPV & Desalination studio"
      aria-busy="true"
    >
      <Text className="sr-only">Loading Agrivoltaics, BIPV and Desalination studio</Text>
      <PageHeader
        loading
        actions={<Skeleton variant="pill" className="h-8 w-44" />}
        stats={STAT_PLACEHOLDERS}
      />
      <div className="grid gap-4 lg:grid-cols-2">
        <SkeletonChart className="h-80" />
        <SkeletonChart className="h-80" />
      </div>
      <SkeletonCard media={false} className="h-44" />
    </DashboardPageShell>
  )
}
