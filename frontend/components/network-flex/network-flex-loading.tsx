import { DashboardPageShell } from '@/components/layout'
import { PageHeader, Skeleton, Text } from '@/components/ui'

export const NETWORK_FLEX_TITLE = 'Network-aware ADMM & P-Q FOR'
export const NETWORK_FLEX_DESCRIPTION =
  'Privacy-preserving three-phase balanced radial LinDistFlow ADMM LEC coordination and TSO-DSO P-Q Feasible Operating Region workbench.'

export function NetworkFlexLoading({
  label = 'Loading network flexibility workbench',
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
          title={NETWORK_FLEX_TITLE}
          description={NETWORK_FLEX_DESCRIPTION}
        />
      }
    >
      <Text className="sr-only">{label}</Text>
      <div className="flex flex-wrap items-center gap-3" aria-hidden="true">
        <Skeleton className="h-9 w-64 rounded-(--radius-md)" />
        <Skeleton className="h-9 w-40 rounded-(--radius-md)" />
        <Skeleton className="h-9 w-36 rounded-(--radius-md)" />
      </div>
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4" aria-hidden="true">
        <Skeleton className="h-24 rounded-(--radius-lg)" />
        <Skeleton className="h-24 rounded-(--radius-lg)" />
        <Skeleton className="h-24 rounded-(--radius-lg)" />
        <Skeleton className="h-24 rounded-(--radius-lg)" />
      </div>
      <div className="grid gap-4 lg:grid-cols-2" aria-hidden="true">
        <Skeleton className="h-80 rounded-(--radius-lg)" />
        <Skeleton className="h-80 rounded-(--radius-lg)" />
      </div>
    </DashboardPageShell>
  )
}
