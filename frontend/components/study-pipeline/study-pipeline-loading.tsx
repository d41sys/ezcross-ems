import { DashboardPageShell } from '@/components/layout'
import { PageHeader, Skeleton, SkeletonCard, SkeletonChart, Text } from '@/components/ui'

export const STUDY_PIPELINE_DESCRIPTION =
  'Six-stage reproducible district energy workflow: site validation, demand/PV hydration, forecast skill, baseline-delta dispatch, 7-pillar MCDA scorecard, and HMAC-signed replay verification.'

export function StudyPipelineLoading({
  label = 'Loading study pipeline workbench',
}: {
  label?: string
}) {
  return (
    <DashboardPageShell
      role="status"
      aria-label={label}
      aria-busy="true"
      header={
        <PageHeader
          back={{ href: '/dashboard', label: 'Dashboard' }}
          title="End-to-End Study Pipeline"
          description={STUDY_PIPELINE_DESCRIPTION}
        />
      }
    >
      <Text className="sr-only">{label}</Text>
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-6" aria-hidden="true">
        {Array.from({ length: 6 }, (_, idx) => (
          <Skeleton key={idx} className="h-20 rounded-xl" />
        ))}
      </div>
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-4" aria-hidden="true">
        <SkeletonCard />
        <SkeletonCard />
        <SkeletonCard />
        <SkeletonCard />
      </div>
      <SkeletonChart />
    </DashboardPageShell>
  )
}
