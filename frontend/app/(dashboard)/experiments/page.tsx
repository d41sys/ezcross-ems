import { type Metadata } from 'next'
import { redirect } from 'next/navigation'
import { auth } from '@/lib/auth'
import { ExperimentsClient } from '@/components/experiments/experiments-client'

export const metadata: Metadata = {
  title: 'Experiments | DigiRES',
  description: 'Run and track forecasting and optimisation experiments.',
}

export default async function ExperimentsPage() {
  const session = await auth()
  if (!session) redirect('/auth/login')

  return <ExperimentsClient token={session.user.accessToken} />
}
