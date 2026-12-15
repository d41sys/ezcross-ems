import { DashboardPageShell } from '@/components/layout'
import { PageHeader, SkeletonCard, SkeletonChart } from '@/components/ui'

export function AnalyticsStudioLoading() {
  return (
    <DashboardPageShell>
      <PageHeader
        loading
        eyebrow="Research Analytics Studio"
        description="Unified pure-calculation workbench for carbon accounting, battery degradation, capacity sweeps, conformal price intervals, IPMVP M&V, and OpenADR 3.0 DR settlement."
        stats={[
          { label: 'Wired Engines', value: '6' },
          { label: 'Standards', value: 'GHG · ASTM · ASHRAE · OpenADR' },
          { label: 'Mode', value: 'Deterministic' },
        ]}
      />
      <div className="grid gap-4 lg:grid-cols-3">
        <SkeletonCard />
        <div className="lg:col-span-2">
          <SkeletonChart />
        </div>
      </div>
    </DashboardPageShell>
  )
}
