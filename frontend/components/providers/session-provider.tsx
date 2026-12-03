'use client'

import type { ReactNode } from 'react'
import type { Session } from 'next-auth'
import { SessionProvider } from 'next-auth/react'

/** `session` comes from the server layout, so pages have the token on first render instead of after a fetch. */
export function AuthSessionProvider({ children, session }: { children: ReactNode; session?: Session | null }) {
  return <SessionProvider session={session} refetchInterval={60}>{children}</SessionProvider>
}
