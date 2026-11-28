import { DashboardPageShell } from '@/components/layout'
import { Card, CardContent, PageHeader, Skeleton } from '@/components/ui'

export default function ExperimentsCompareLoading() {
  return (
    <DashboardPageShell aria-busy="true">
      <PageHeader title="Compare experiments" back={{ href: '/experiments', label: 'Experiments' }} />

      {/* Experiment chips */}
      <div className="flex flex-wrap gap-2">
        {[80, 96, 72].map((w, i) => (
          <Skeleton key={i} className="h-6" style={{ width: w }} />
        ))}
      </div>

      {/* Comparison insights */}
      <Card>
        <CardContent className="flex flex-col gap-2 px-4 py-3">
          <Skeleton variant="text" className="h-4 w-40" />
          <Skeleton variant="text" className="h-3 w-64" />
        </CardContent>
      </Card>

      {/* Metrics comparison: title, description, header + 5 metric rows */}
      <Card>
        <CardContent className="flex flex-col gap-4 p-5">
          <div className="flex flex-col gap-1.5">
            <Skeleton variant="text" className="h-4 w-36" />
            <Skeleton variant="text" className="h-3 w-80" />
          </div>
          <div className="flex flex-col divide-y divide-(--border-subtle)">
            {Array.from({ length: 6 }).map((_, i) => (
              <div key={i} className="grid grid-cols-4 gap-4 py-3">
                <Skeleton variant="text" className="h-3 w-16" />
                <Skeleton variant="text" className="h-3 w-24" />
                <Skeleton variant="text" className="h-3 w-24" />
                <Skeleton variant="text" className="h-3 w-24" />
              </div>
            ))}
          </div>
        </CardContent>
      </Card>
    </DashboardPageShell>
  )
}
