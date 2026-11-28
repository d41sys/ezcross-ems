import type { Metadata } from 'next'
import { redirect } from 'next/navigation'

import { auth } from '@/lib/auth'
import { ResultsPage } from '@/components/demonstrations/screens/ResultsPage'

export const metadata: Metadata = {
  title: 'Optimization results | DigiRES',
  description: 'Run results: operations overview, energy flow Sankey, control schedule, and explainability.',
}

export default async function Page() {
  const session = await auth()
  if (!session) redirect('/auth/login')

  return <ResultsPage token={session.user.accessToken} />
}
