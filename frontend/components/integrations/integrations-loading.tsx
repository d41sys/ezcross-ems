import { DashboardPageShell } from '@/components/layout'
import { PageHeader, Skeleton, SkeletonCard, Text } from '@/components/ui'

export function IntegrationsLoading() {
  return (
    <DashboardPageShell role="status" aria-label="Loading integrations" aria-busy="true">
      <Text as="span" className="sr-only">
        Loading integrations
      </Text>

      <PageHeader
        title="Integrations"
        description="Manage Personal Access Tokens for machine clients and HMAC-SHA256 signed outbound webhooks."
      />

      <div className="flex flex-col gap-6">
        <div className="flex items-center gap-2">
          <Skeleton className="h-9 w-44" />
          <Skeleton className="h-9 w-44" />
        </div>
        <SkeletonCard media={false} />
      </div>
    </DashboardPageShell>
  )
}
