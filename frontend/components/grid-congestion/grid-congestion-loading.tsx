import { DashboardPageShell } from '@/components/layout'
import { PageHeader, Skeleton, Text } from '@/components/ui'

export const GRID_CONGESTION_DESCRIPTION =
  'Screen radial feeder Volt-Var hosting capacity, evaluate GOPACS IDCONS & ATR85 non-firm contracts, and size hybrid PV + Wind + BESS cable pooling.'

export function GridCongestionLoading({
  label = 'Loading grid congestion workbench',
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
          title="Grid congestion"
          description={GRID_CONGESTION_DESCRIPTION}
        />
      }
    >
      <Text className="sr-only">{label}</Text>
      <div className="flex flex-wrap items-center gap-3" aria-hidden="true">
        <Skeleton className="h-9 w-64 rounded-lg" />
        <Skeleton className="h-9 w-48 rounded-lg" />
        <Skeleton className="h-9 w-36 rounded-lg" />
      </div>
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4" aria-hidden="true">
        <Skeleton className="h-24 rounded-xl" />
        <Skeleton className="h-24 rounded-xl" />
        <Skeleton className="h-24 rounded-xl" />
        <Skeleton className="h-24 rounded-xl" />
      </div>
      <div className="grid gap-4 lg:grid-cols-2" aria-hidden="true">
        <Skeleton className="h-80 rounded-xl" />
        <Skeleton className="h-80 rounded-xl" />
      </div>
      <Skeleton className="h-56 rounded-xl" aria-hidden="true" />
    </DashboardPageShell>
  )
}
