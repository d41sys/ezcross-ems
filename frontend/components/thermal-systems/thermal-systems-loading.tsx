import { DashboardPageShell } from '@/components/layout'
import { Card, CardContent, PageHeader, Skeleton, SkeletonChart } from '@/components/ui'

export function ThermalSystemsLoading() {
  return (
    <DashboardPageShell
      header={
        <PageHeader
          loading
          eyebrow="Thermal Systems & Seasonal Storage"
          title="Thermal & WKO Studio"
          stats={[
            { label: 'Primary Energy / Uplift', value: '—' },
            { label: 'Cost Savings', value: '—' },
            { label: 'CO2 Reduction', value: '—' },
            { label: 'Compliance & Balance', value: '—' },
          ]}
        />
      }
    >
      <div className="flex flex-col gap-4" role="status" aria-label="Loading thermal systems workbench">
        <Skeleton className="h-10 w-full max-w-2xl" />
        <Card rounded="xl">
          <CardContent className="grid grid-cols-1 gap-4 p-5 sm:grid-cols-2 lg:grid-cols-4">
            <Skeleton className="h-14 w-full" />
            <Skeleton className="h-14 w-full" />
            <Skeleton className="h-14 w-full" />
            <Skeleton className="h-14 w-full" />
          </CardContent>
        </Card>
        <SkeletonChart className="h-80 w-full" />
      </div>
    </DashboardPageShell>
  )
}
