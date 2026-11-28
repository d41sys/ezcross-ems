import { DashboardPageShell } from '@/components/layout'
import { PageHeader, Skeleton, SkeletonCard, Text } from '@/components/ui'

export default function SettingsLoading() {
  return (
    <DashboardPageShell role="status" aria-label="Loading settings" aria-busy="true">
      <Text as="span" className="sr-only">
        Loading settings
      </Text>

      <PageHeader
        title="Settings"
        description="Manage your profile, display preferences, credentials, and workspace configuration."
      />

      <div className="grid gap-6 lg:grid-cols-[13rem_minmax(0,1fr)] lg:gap-12">
        {/* Section nav */}
        <div className="flex flex-col gap-1">
          <Skeleton className="h-10 w-full lg:hidden" />
          {['profile', 'appearance', 'security', 'workspace', 'configuration'].map((section) => (
            <Skeleton key={section} className="hidden h-9 w-full lg:block" />
          ))}
        </div>

        {/* Section card */}
        <div className="flex min-w-0 flex-col gap-6">
          <SkeletonCard media={false} />
        </div>
      </div>
    </DashboardPageShell>
  )
}
