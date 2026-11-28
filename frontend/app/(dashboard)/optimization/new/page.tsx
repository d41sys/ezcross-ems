import type { Metadata } from 'next'
import { redirect } from 'next/navigation'

import { auth } from '@/lib/auth'
import { SetupPage } from '@/components/demonstrations/screens/SetupPage'

export const metadata: Metadata = {
  title: 'New optimization run | DigiRES',
  description: 'Configure and run an optimisation against a demonstration environment.',
}

export default async function Page() {
  const session = await auth()
  if (!session) redirect('/auth/login')

  return <SetupPage token={session.user.accessToken} />
}
