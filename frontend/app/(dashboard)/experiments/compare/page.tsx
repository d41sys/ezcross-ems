import { type Metadata } from 'next'
import { redirect } from 'next/navigation'
import {  } from '@/components/ui/solar-icons'
import { DashboardPageShell } from '@/components/layout'
import { auth } from '@/lib/auth'
import { CompareExperimentsClient } from './compare-experiments-client'
import { PageHeader } from '@/components/ui'

export const metadata: Metadata = {
  title: 'Compare experiments | DigiRES',
  description:
    'Compare experiment results across multiple runs with head-to-head metric analysis.',
}

export default async function CompareExperimentsPage() {
  const session = await auth()
  if (!session) redirect('/auth/login')

  return (
    <DashboardPageShell>
      <PageHeader
        title="Compare experiments"
        back={{ href: '/experiments', label: 'Experiments' }}
      />
      <CompareExperimentsClient token={session.user.accessToken} />
    </DashboardPageShell>
  )
}
