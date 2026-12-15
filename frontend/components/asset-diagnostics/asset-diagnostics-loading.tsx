import { DashboardPageShell } from '@/components/layout'
import { PageHeader, Skeleton, Text } from '@/components/ui'

export function AssetDiagnosticsLoading({
  label = 'Loading asset diagnostics workbench',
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
          title="Asset Diagnostics & Commissioning"
          description="Second-life BESS rack synthesis, coupled electro-thermal TMS optimization, PV IEC 61724 fault analysis, and pre-simulation site validation."
        />
      }
    >
      <Text className="sr-only">{label}</Text>
      <div className="flex flex-wrap items-center gap-3" aria-hidden="true">
        <Skeleton className="h-9 w-56 rounded-md" />
        <Skeleton className="h-9 w-44 rounded-md" />
        <Skeleton className="h-9 w-36 rounded-md" />
      </div>
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4" aria-hidden="true">
        <Skeleton className="h-28 rounded-xl" />
        <Skeleton className="h-28 rounded-xl" />
        <Skeleton className="h-28 rounded-xl" />
        <Skeleton className="h-28 rounded-xl" />
      </div>
      <div className="grid gap-4 lg:grid-cols-2" aria-hidden="true">
        <Skeleton className="h-80 rounded-xl" />
        <Skeleton className="h-80 rounded-xl" />
      </div>
    </DashboardPageShell>
  )
}
