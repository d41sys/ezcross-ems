import { type Metadata } from 'next'
import { auth } from '../../../../lib/auth'
import { redirect } from 'next/navigation'
import { DashboardPageShell } from '@/components/layout'
import { SettingsClient } from '@/components/settings/settings-client'

export const metadata: Metadata = {
  title: 'Settings | DigiRES',
  description:
    'Manage your account profile, appearance preferences, security settings, and workspace configuration.',
}

export default async function SettingsPage() {
  const session = await auth()
  if (!session) redirect('/auth/login')
  return (
    <DashboardPageShell>
      <SettingsClient
        token={session.user.accessToken}
        user={{
          name: session.user.name ?? '',
          email: session.user.email ?? '',
        }}
      />
    </DashboardPageShell>
  )
}
