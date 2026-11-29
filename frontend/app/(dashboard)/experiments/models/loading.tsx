import { DashboardPageShell } from '@/components/layout'
import { Card, CardContent, ChartCard, PageHeader, Skeleton } from '@/components/ui'

export default function ExperimentsModelsLoading() {
  return (
    <DashboardPageShell aria-busy="true">
      <PageHeader
        title="Model comparison"
        description="Compare forecasting model performance across all available models. Review metrics, accuracy trends, and identify the best model for your use case."
        back={{ href: '/experiments', label: 'Experiments' }}
      />

      <div className="flex flex-col gap-4">
        {/* ModelComparisonTable: summary card */}
        <Card>
          <CardContent className="flex flex-col gap-3 p-5">
            <Skeleton variant="text" className="h-4 w-40" />
            <Skeleton variant="text" className="h-3 w-64" />
          </CardContent>
        </Card>

        {/* ModelComparisonTable: metrics table card */}
        <Card>
          <CardContent className="flex flex-col gap-3 p-5">
            <Skeleton variant="text" className="h-4 w-48" />
            <Skeleton variant="text" className="h-3 w-72" />
            {Array.from({ length: 5 }).map((_, i) => (
              <Skeleton key={i} variant="text" className="h-4 w-full" />
            ))}
          </CardContent>
        </Card>

        {/* AccuracyChart (ChartCard) */}
        <ChartCard title="Forecast accuracy over time" loading height={384} />
      </div>
    </DashboardPageShell>
  )
}
