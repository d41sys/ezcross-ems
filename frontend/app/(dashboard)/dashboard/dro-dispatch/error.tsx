'use client'

import { DroDispatchErrorFallback } from '@/components/dro-dispatch/dro-dispatch-loading'

interface Props {
  error: Error & { digest?: string }
  reset: () => void
}

export default function DroDispatchRouteError({ error, reset }: Props) {
  return <DroDispatchErrorFallback error={error} reset={reset} />
}
