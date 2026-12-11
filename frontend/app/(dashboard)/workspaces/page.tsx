import { type Metadata } from 'next'
import { redirect } from 'next/navigation'
import { DashboardPageShell } from '@/components/layout'
import { WorkspacesClient } from '@/components/workspace/workspaces-client'
import { auth } from '@/lib/auth'

export const metadata: Metadata = {
  title: 'Workspaces | DigiRES',
  description:
    'Planning contexts with their own environments, simulations and team access.',
}

export default async function WorkspacesPage({
  searchParams,
}: {
  searchParams: Promise<{ create?: string }>
}) {
  const [session, resolvedSearchParams] = await Promise.all([auth(), searchParams])
  if (!session) redirect('/auth/login')

  return (
    <DashboardPageShell>
      <WorkspacesClient
        token={session.user.accessToken}
        openCreate={resolvedSearchParams.create === '1'}
      />
    </DashboardPageShell>
  )
}
