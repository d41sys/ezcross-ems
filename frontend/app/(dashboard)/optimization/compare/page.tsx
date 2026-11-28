import type { Metadata } from 'next'
import { redirect } from 'next/navigation'

import { auth } from '@/lib/auth'
import { CompareView } from '@/components/demonstrations/screens/CompareView'

export const metadata: Metadata = {
  title: 'Compare runs | DigiRES',
  description: 'Multi-run comparison: best-per-metric table, overlay chart, savings read-out.',
}

export default async function Page() {
  const session = await auth()
  if (!session) redirect('/auth/login')

  return <CompareView token={session.user.accessToken} />
}
