'use client'

import { RouteError } from '@/components/layout'

export default function NetworkFlexError({
  error,
  reset,
}: {
  error: Error & { digest?: string }
  reset: () => void
}) {
  return <RouteError error={error} reset={reset} label="network-aware ADMM & P-Q FOR" />
}
