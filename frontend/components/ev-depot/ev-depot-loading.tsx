import { DashboardPageShell } from '@/components/layout'
import {
  Card,
  CardContent,
  PageHeader,
  SkeletonCard,
  SkeletonChart,
  SkeletonTable,
} from '@/components/ui'

export function EvDepotLoading() {
  return (
    <DashboardPageShell
      header={
        <PageHeader
          loading
          stats={[
            { label: 'Peak Reduction', value: '' },
            { label: 'Net Cost Savings', value: '' },
            { label: 'Departure Fulfillment', value: '' },
            { label: 'Energy Reconciliation', value: '' },
          ]}
        />
      }
    >
      <Card rounded="xl" className="border-(--border-default) bg-(--surface-bg) shadow-none">
        <CardContent className="p-4">
          <SkeletonCard />
        </CardContent>
      </Card>
      <SkeletonChart />
      <SkeletonTable rows={6} columns={7} />
    </DashboardPageShell>
  )
}
