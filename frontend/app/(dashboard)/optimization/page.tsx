import type { Metadata } from 'next'
import { redirect } from 'next/navigation'

import { auth } from '@/lib/auth'
import { ExperimentsList } from '@/components/demonstrations/screens/ExperimentsList'

export const metadata: Metadata = {
  title: 'Optimization | DigiRES',
  description: 'Experiment runs with multi-run comparison across optimization environments.',
}

export default async function Page() {
  const session = await auth()
  if (!session) redirect('/auth/login')

  return <ExperimentsList token={session.user.accessToken} />
}
