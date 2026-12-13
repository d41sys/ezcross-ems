import { DashboardPageShell } from '@/components/layout'
import { Card, CardContent, CardHeader, PageHeader, Skeleton, SkeletonChart } from '@/components/ui'

export function P2xHydrogenLoading() {
  return (
    <DashboardPageShell
      spacing="default"
      header={
        <PageHeader
          loading
          stats={[
            { label: 'Net LCOH', value: '—' },
            { label: 'GHG Intensity', value: '—' },
            { label: 'RFNBO Share', value: '—' },
            { label: 'Compliance', value: '—' },
          ]}
        />
      }
    >
      <div className="flex flex-col gap-6">
        <div className="flex gap-2">
          <Skeleton className="h-9 w-48" />
          <Skeleton className="h-9 w-48" />
          <Skeleton className="h-9 w-48" />
        </div>
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
          <Card rounded="xl">
            <CardHeader>
              <Skeleton className="h-5 w-48" />
              <Skeleton className="h-4 w-72" />
            </CardHeader>
            <CardContent>
              <SkeletonChart className="h-72" />
            </CardContent>
          </Card>
          <Card rounded="xl">
            <CardHeader>
              <Skeleton className="h-5 w-48" />
              <Skeleton className="h-4 w-72" />
            </CardHeader>
            <CardContent>
              <SkeletonChart className="h-72" />
            </CardContent>
          </Card>
        </div>
      </div>
    </DashboardPageShell>
  )
}
