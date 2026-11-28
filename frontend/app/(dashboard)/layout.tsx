import { redirect } from 'next/navigation'

import { AuthSessionProvider } from '../../components/providers/session-provider'
import { DashboardShell } from '../../components/layout/dashboard-shell'
import { WorkspaceInitializer } from '../../components/workspace/workspace-initializer'
import { auth } from '../../lib/auth'

export default async function ProtectedDashboardLayout({
  children,
}: {
  children: React.ReactNode
}) {
  const session = await auth()
  if (!session?.user) redirect('/auth/login')

  return (
    <AuthSessionProvider session={session}>
      <WorkspaceInitializer />
      <DashboardShell
        userName={session.user.name ?? session.user.email?.split('@')[0] ?? 'User'}
        userEmail={session.user.email ?? ''}
      >
        {children}
      </DashboardShell>
    </AuthSessionProvider>
  )
}
