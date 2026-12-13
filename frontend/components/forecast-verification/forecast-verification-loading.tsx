import { DashboardPageShell } from '@/components/layout'
import { PageHeader, Skeleton, Text } from '@/components/ui'

export const FORECAST_VERIFICATION_DESCRIPTION =
  'Multivariate proper scoring (Energy & Variogram), Kupiec/Christoffersen interval backtesting, Finite-Sample Modified Diebold-Mariano significance testing, and non-Gaussian conformalized MinT reconciliation.'

export function ForecastVerificationLoading({
  label = 'Loading forecast verification workbench',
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
          title="Forecast verification"
          description={FORECAST_VERIFICATION_DESCRIPTION}
        />
      }
    >
      <Text className="sr-only">{label}</Text>
      <div className="flex flex-col gap-5" aria-hidden="true">
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          <Skeleton className="h-24 rounded-xl" />
          <Skeleton className="h-24 rounded-xl" />
          <Skeleton className="h-24 rounded-xl" />
          <Skeleton className="h-24 rounded-xl" />
        </div>
        <Skeleton className="h-10 w-96 max-w-full rounded-lg" />
        <Skeleton className="h-80 w-full rounded-xl" />
      </div>
    </DashboardPageShell>
  )
}
