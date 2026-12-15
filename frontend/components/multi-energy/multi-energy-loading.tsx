import { DashboardPageShell } from '@/components/layout'
import { PageHeader, Skeleton, Text } from '@/components/ui'

export const MULTI_ENERGY_DESCRIPTION =
  'Evaluate ISO 13790 5R1C building thermal mass flexibility, cross-carrier sector coupling, and 4GDH / 5GDHC district heating heat-loss savings.'

export function MultiEnergyLoading({
  label = 'Loading multi-energy district workbench',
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
          title="Multi-energy district"
          description={MULTI_ENERGY_DESCRIPTION}
        />
      }
    >
      <Text className="sr-only">{label}</Text>
      <div className="flex flex-col gap-4" aria-hidden="true">
        <div className="flex flex-wrap items-center gap-2">
          <Skeleton className="h-9 w-56 rounded-lg" />
          <Skeleton className="h-9 w-48 rounded-lg" />
          <Skeleton className="h-9 w-36 rounded-lg" />
        </div>
        <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
          <Skeleton className="h-24 rounded-xl" />
          <Skeleton className="h-24 rounded-xl" />
          <Skeleton className="h-24 rounded-xl" />
          <Skeleton className="h-24 rounded-xl" />
        </div>
        <div className="grid gap-4 lg:grid-cols-[340px_minmax(0,1fr)]">
          <Skeleton className="h-96 rounded-xl" />
          <Skeleton className="h-96 rounded-xl" />
        </div>
      </div>
    </DashboardPageShell>
  )
}
