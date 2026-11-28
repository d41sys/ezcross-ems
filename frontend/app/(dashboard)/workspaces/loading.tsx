import { DashboardPageShell } from '@/components/layout'
import { PageHeader } from '@/components/ui'
import { WorkspacesSkeleton } from '@/components/workspace/workspaces-client'

export default function WorkspacesLoading() {
  return (
    <DashboardPageShell>
      <div className="flex flex-col gap-6">
        <PageHeader
          title="Workspaces"
          description="Planning contexts with their own environments, simulations and team access."
        />
        <WorkspacesSkeleton />
      </div>
    </DashboardPageShell>
  )
}
