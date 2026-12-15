import { type Metadata } from 'next'
import { redirect } from 'next/navigation'

import { auth } from '../../../../lib/auth'
import { DashboardPageShell } from '@/components/layout'
import { IntegrationsClient } from '@/components/integrations/integrations-client'

export const metadata: Metadata = {
  title: 'Integrations | DigiRES',
  description:
    'Manage Personal Access Tokens for machine clients and HMAC-SHA256 signed outbound webhooks.',
}

export default async function IntegrationsPage() {
  const session = await auth()
  if (!session) redirect('/auth/login')
  return (
    <DashboardPageShell>
      <IntegrationsClient token={session.user.accessToken} />
    </DashboardPageShell>
  )
}
